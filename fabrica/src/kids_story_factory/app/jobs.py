"""Persistent job queue for the app.

The Streamlit UI only enqueues jobs (one JSON file each under data/app_jobs/). A detached worker process runs
them one at a time through the tested CLI, so long productions survive browser refreshes, closed tabs and app
restarts, and paid APIs are never hit by parallel clicks.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.utils import atomic_write_json

ACTIVE = ("queued", "running")
HEARTBEAT_STALE_SECONDS = 45


@dataclass(frozen=True)
class ActionDef:
    key: str
    label: str
    running_label: str


ACTIONS: dict[str, ActionDef] = {a.key: a for a in (
    ActionDef("produce", "Produzir vídeo", "Produzindo o vídeo"),
    ActionDef("retry", "Continuar produção", "Continuando a produção"),
    ActionDef("regenerate_script", "Gerar outro roteiro", "Gerando outro roteiro e produzindo"),
    ActionDef("approve_upload", "Aprovar e enviar ao YouTube", "Enviando ao YouTube"),
    ActionDef("upload_again", "Tentar enviar de novo", "Enviando ao YouTube"),
    ActionDef("publish", "Publicar para todos", "Publicando no YouTube"),
    ActionDef("unpublish", "Deixar privado", "Deixando o vídeo privado"),
    ActionDef("redo_thumbnail", "Refazer a capa", "Refazendo a capa"),
    ActionDef("redo_video", "Remontar o vídeo", "Remontando o vídeo"),
    ActionDef("produce_all", "Produzir todas as novas", "Produzindo as histórias novas"),
    ActionDef("sync_sheet", "Atualizar a planilha", "Atualizando a planilha"),
    ActionDef("youtube_auth", "Reconectar o YouTube", "Aguardando login do YouTube no navegador"),
    ActionDef("sheets_auth", "Reconectar a planilha", "Aguardando login do Google no navegador"),
    ActionDef("standalone_upload", "Aprovar e enviar vídeo avulso", "Enviando o vídeo avulso ao YouTube"),
    ActionDef("standalone_upload_again", "Tentar enviar de novo", "Enviando o vídeo avulso ao YouTube"),
    ActionDef("standalone_public", "Publicar para todos", "Publicando o vídeo avulso"),
    ActionDef("standalone_unlisted", "Deixar só com link", "Deixando o vídeo avulso só com link"),
    ActionDef("standalone_private", "Deixar privado", "Deixando o vídeo avulso privado"),
    ActionDef("standalone_instagram", "Postar no Instagram", "Postando no Instagram (Reels)"),
    ActionDef("standalone_instagram_again", "Tentar postar de novo", "Postando no Instagram (Reels)"),
    ActionDef("cloud_sync", "Guardar tudo na nuvem agora", "Guardando os vídeos na nuvem"),
    ActionDef("cloud_restore", "Baixar da nuvem", "Baixando o vídeo da nuvem"),
    ActionDef("youtube_download", "Baixar o vídeo", "Baixando o vídeo do YouTube"),
)}


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_steps(action: str, story_id: str | None, settings: Settings, options: dict[str, Any]) -> list[list[str]]:
    """CLI argument lists for an action (everything goes through the same tested commands)."""
    mode = ["--mode", settings.app.production_mode]
    operator = options.get("operator") or settings.app.operator_name
    sid = ["--story-id", story_id or ""]
    upload = ["upload", *sid, *mode, "--set", "pipeline.enable_upload=true"]
    publish = ["set-privacy", *sid, "--privacy", "public", "--by", operator, "--mode", "PRODUCTION"]
    # Standalone videos (vídeo avulso): story_id carries the standalone id (AV001...)
    av = ["--standalone-id", story_id or ""]
    av_upload = ["standalone-upload", *av, *mode, "--set", "pipeline.enable_upload=true"]
    # Instagram has no private mode: the approval step is the only gate before the Reel is public
    av_instagram = ["standalone-instagram", *av, *mode, "--set", "pipeline.enable_upload=true"]

    def av_privacy(privacy: str) -> list[str]:
        return ["standalone-privacy", *av, "--privacy", privacy, "--by", operator, "--mode", "PRODUCTION"]

    steps: dict[str, list[list[str]]] = {
        "produce": [["generate", *sid, *mode]],
        "retry": [["generate", *sid, *mode]],
        "regenerate_script": [["generate", *sid, *mode, "--rewind-to", "VALIDATED"]],
        "approve_upload": [["approve", *sid, "--by", operator, *mode], upload]
                          + ([publish] if options.get("privacy") == "public" else []),
        "upload_again": [upload],
        "publish": [publish],
        "unpublish": [["set-privacy", *sid, "--privacy", "private", "--by", operator, *mode]],
        "redo_thumbnail": [["thumbnail", *sid, *mode] + (["--set-on-youtube"] if options.get("on_youtube") else [])],
        "redo_video": [["render", *sid, "--force", *mode]],
        # From the app, "produce all" means all new rows of the tab the operator is looking at
        "produce_all": [["batch", *mode] + (["--content-type", options["content_type"]]
                                            if options.get("content_type") else [])],
        "sync_sheet": [["sync-sheet"]],
        "youtube_auth": [["youtube-auth"]],
        "sheets_auth": [["sheets-auth"]],
        "standalone_upload": [["standalone-approve", *av, "--by", operator], av_upload]
                             + ([av_privacy(options["privacy"])] if options.get("privacy") in ("public", "unlisted")
                                else []),
        "standalone_upload_again": [av_upload],
        "standalone_public": [av_privacy("public")],
        "standalone_unlisted": [av_privacy("unlisted")],
        "standalone_private": [av_privacy("private")],
        "standalone_instagram": [["standalone-instagram-approve", *av, "--by", operator], av_instagram],
        "standalone_instagram_again": [av_instagram],
        # Cloud archive: sync everything (idempotent); restore one video (AV... = standalone, otherwise a story)
        "cloud_sync": [["cloud-sync"]],
        "cloud_restore": [["cloud-restore", *(av if (story_id or "").upper().startswith("AV") else sid)]],
        # Saved from a YouTube link: story_id carries the YouTube video id (one download of a video at a time)
        "youtube_download": [["youtube-download", "--url", str(options.get("url") or ""),
                              *(["--audio-only"] if options.get("audio_only")
                                else ["--height", str(int(options.get("height") or settings.downloads.default_height))]),
                              "--by", operator]],
    }
    if action not in steps:
        raise KeyError(f"unknown action {action!r}")
    return steps[action]


@dataclass
class Job:
    id: str
    action: str
    story_id: str | None
    steps: list[list[str]]
    status: str = "queued"  # queued | running | done | failed | cancelled
    created_at: str = field(default_factory=now_iso)
    started_at: str | None = None
    finished_at: str | None = None
    current_step: int = 0
    exit_code: int | None = None
    log_path: str = ""
    message: str = ""
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        definition = ACTIONS.get(self.action)
        return definition.label if definition else self.action

    @property
    def running_label(self) -> str:
        definition = ACTIONS.get(self.action)
        return definition.running_label if definition else self.action

    @property
    def active(self) -> bool:
        return self.status in ACTIVE

    def duration_seconds(self) -> float | None:
        if not self.started_at:
            return None
        end = self.finished_at or now_iso()
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        return (datetime.strptime(end, fmt) - datetime.strptime(self.started_at, fmt)).total_seconds()

    def log_tail(self, lines: int = 40) -> str:
        try:
            text = Path(self.log_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.strip().splitlines()[-lines:])


class JobStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.directory = settings.path("data/app_jobs")
        self.log_directory = settings.path(settings.paths.logs) / "app_jobs"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.log_directory.mkdir(parents=True, exist_ok=True)

    # -- persistence -----------------------------------------------------------

    def _path(self, job_id: str) -> Path:
        return self.directory / f"{job_id}.json"

    def save(self, job: Job) -> Job:
        atomic_write_json(self._path(job.id), asdict(job))
        return job

    def load(self, job_id: str) -> Job | None:
        try:
            return Job(**json.loads(self._path(job_id).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None

    def list(self, limit: int | None = None) -> list[Job]:
        jobs = []
        for path in self.directory.glob("*.json"):
            if path.name == "worker.json":
                continue
            job = self.load(path.stem)
            if job:
                jobs.append(job)
        jobs.sort(key=lambda j: j.created_at + j.id, reverse=True)
        return jobs[:limit] if limit else jobs

    # -- queue operations --------------------------------------------------------

    def enqueue(self, action: str, story_id: str | None = None, **options: Any) -> Job:
        # "Produce all" of the kids tab and of the documentary tab are different jobs: look for a match among
        # every active job (the first one found may belong to the other tab)
        existing = self.active_for(story_id, action, content_type=options.get("content_type"))
        if existing:
            return existing
        stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        job_id = f"{stamp}-{action}-{story_id or 'all'}-{uuid.uuid4().hex[:4]}"
        job = Job(id=job_id, action=action, story_id=story_id,
                  steps=build_steps(action, story_id, self.settings, options), options=options,
                  log_path=str(self.log_directory / f"{job_id}.log"))
        self.save(job)
        self.ensure_worker()
        return job

    def active_for(self, story_id: str | None, action: str | None = None,
                   content_type: str | None = None) -> Job | None:
        """An active job for this story and action; for tab-wide jobs, also of this tab's content type."""
        for job in self.list():
            if (job.active and job.story_id == story_id and (action is None or job.action == action)
                    and job.options.get("content_type") == content_type):
                return job
        return None

    def active_jobs(self) -> list[Job]:
        return sorted((j for j in self.list() if j.active), key=lambda j: j.created_at)

    def cancel(self, job_id: str) -> bool:
        job = self.load(job_id)
        if job is None or job.status != "queued":
            return False
        job.status, job.finished_at, job.message = "cancelled", now_iso(), "Cancelado antes de começar"
        self.save(job)
        return True

    def next_queued(self) -> Job | None:
        queued = sorted((j for j in self.list() if j.status == "queued"), key=lambda j: j.created_at + j.id)
        return queued[0] if queued else None

    # -- worker ------------------------------------------------------------------

    @property
    def worker_file(self) -> Path:
        return self.directory / "worker.json"

    def worker_alive(self) -> bool:
        try:
            data = json.loads(self.worker_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return time.time() - float(data.get("heartbeat", 0)) < HEARTBEAT_STALE_SECONDS

    def recover_stale(self) -> None:
        """A running job whose worker died (PC restarted, process killed) is marked failed; checkpoints make a retry safe."""
        if self.worker_alive():
            return
        for job in self.list():
            if job.status == "running":
                job.status, job.finished_at = "failed", now_iso()
                job.message = "A tarefa foi interrompida (o computador ou o aplicativo foi fechado). Clique para continuar."
                self.save(job)

    def ensure_worker(self) -> bool:
        """Start the background worker when there is queued work and no live worker. Returns True if started."""
        self.recover_stale()
        if self.worker_alive() or self.next_queued() is None:
            return False
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "KSF_PROJECT_ROOT": str(self.settings.root)}
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        log = (self.log_directory / "worker.log").open("ab")
        subprocess.Popen([sys.executable, "-m", "kids_story_factory.app.worker"], cwd=str(self.settings.root),
                         stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                         creationflags=flags, close_fds=True)
        atomic_write_json(self.worker_file, {"pid": None, "heartbeat": time.time(), "starting": True})
        return True
