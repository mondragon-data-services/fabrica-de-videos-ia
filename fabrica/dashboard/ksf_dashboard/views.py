"""Dashboard views: read-only over the pipeline index/manifests; actions delegate to the CLI in subprocesses."""

from __future__ import annotations

import json
import mimetypes
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from django.conf import settings as django_settings
from django.http import FileResponse, Http404, HttpRequest, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from kids_story_factory.config import Settings, load_settings
from kids_story_factory.database import Database
from kids_story_factory.models import Manifest, StoryStatus
from kids_story_factory.pipeline import stages
from kids_story_factory.pipeline.checkpoints import ManifestStore

ERROR_STATES = {"FAILED", "RETRY_PENDING", "BLOCKED"}
CHECKLIST = [("Script", StoryStatus.SCRIPT_APPROVED), ("Characters", StoryStatus.VISUAL_BIBLE_CREATED),
             ("Audio", StoryStatus.AUDIO_GENERATED), ("Images", StoryStatus.IMAGES_GENERATED),
             ("Video", StoryStatus.VIDEO_RENDERED), ("Thumbnail", StoryStatus.THUMBNAIL_GENERATED),
             ("Quality", StoryStatus.QUALITY_CHECKED)]
ACTIONS = {
    "generate": ["generate"],
    "retry": ["generate"],
    "regenerate": ["render", "--force"],
    "quality": ["quality"],
    "upload": ["upload"],
}


class TokenMiddleware:
    """Optional shared-token gate (DASHBOARD_TOKEN) for when the dashboard is exposed beyond localhost."""

    def __init__(self, get_response):  # type: ignore[no-untyped-def]
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        token = django_settings.DASHBOARD_TOKEN
        if token:
            supplied = request.GET.get("token") or request.COOKIES.get("ksf_token")
            if supplied != token:
                return HttpResponseForbidden("dashboard token required")
        response = self.get_response(request)
        if token and request.GET.get("token") == token:
            response.set_cookie("ksf_token", token, httponly=True, samesite="Strict")
        return response


@lru_cache(maxsize=1)
def pipeline_settings() -> Settings:
    return load_settings(root=Path(django_settings.PROJECT_ROOT))


def db() -> Database:
    s = pipeline_settings()
    return Database(s.path(s.paths.database))


def store() -> ManifestStore:
    return ManifestStore(pipeline_settings())


def _load(story_id: str) -> Manifest:
    manifest = store().load(story_id)
    if manifest is None:
        raise Http404("story not found")
    return manifest


def _media_url(path: str | None) -> str | None:
    if not path:
        return None
    root = pipeline_settings().path(pipeline_settings().paths.output).resolve()
    try:
        return "/media/" + Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return None


# ----------------------------------------------------------------------------- jobs


@dataclass
class Job:
    id: str
    story_id: str
    action: str
    command: list[str]
    log_path: Path
    started_at: str
    process: subprocess.Popen[bytes] | None = field(default=None, repr=False)

    @property
    def status(self) -> str:
        if self.process is None:
            return "unknown"
        code = self.process.poll()
        return "running" if code is None else ("done" if code == 0 else f"exit {code}")

    def tail(self, lines: int = 25) -> str:
        try:
            return "\n".join(self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
        except OSError:
            return ""


JOBS: dict[str, Job] = {}
_jobs_lock = threading.Lock()


def start_job(story_id: str, action: str) -> Job:
    s = pipeline_settings()
    with _jobs_lock:
        for job in JOBS.values():
            if job.story_id == story_id and job.status == "running":
                return job
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        log_dir = s.path(s.paths.logs) / "dashboard_jobs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{story_id}_{action}_{stamp}.log"
        command = [sys.executable, "-m", "kids_story_factory", *ACTIONS[action], "--story-id", story_id]
        handle = log_path.open("wb")
        process = subprocess.Popen(command, cwd=str(s.root), stdout=handle, stderr=subprocess.STDOUT)
        job = Job(id=f"{story_id}-{action}-{stamp}", story_id=story_id, action=action, command=command,
                  log_path=log_path, started_at=stamp, process=process)
        JOBS[job.id] = job
        return job


# ----------------------------------------------------------------------------- pages


def _base_context(request: HttpRequest, active: str) -> dict[str, Any]:
    s = pipeline_settings()
    return {"active": active, "mode": s.mode.value, "upload_enabled": s.pipeline.enable_upload,
            "running_jobs": sum(1 for j in JOBS.values() if j.status == "running")}


def stories(request: HttpRequest) -> HttpResponse:
    database = db()
    rows = database.list_stories()
    return render(request, "list.html", {**_base_context(request, "stories"), "title": "Stories", "rows": rows,
                                         "counts": database.status_counts()})


def queue(request: HttpRequest) -> HttpResponse:
    done = {"READY_TO_UPLOAD", "PUBLISHED"} | ERROR_STATES
    rows = [r for r in db().list_stories() if r["status"] not in done]
    return render(request, "list.html", {**_base_context(request, "queue"), "title": "Production Queue", "rows": rows})


def failed(request: HttpRequest) -> HttpResponse:
    rows = db().list_stories(sorted(ERROR_STATES))
    return render(request, "list.html", {**_base_context(request, "failed"), "title": "Failed Jobs", "rows": rows})


def costs(request: HttpRequest) -> HttpResponse:
    database = db()
    summary = database.cost_summary()
    per_story = sorted(database.list_stories(), key=lambda r: r.get("estimated_cost") or 0, reverse=True)
    s = pipeline_settings()
    return render(request, "costs.html", {**_base_context(request, "costs"), "summary": summary, "per_story": per_story,
                                          "total": round(sum((r["cost_usd"] or 0) for r in summary), 4),
                                          "budget": s.budget})


def assets(request: HttpRequest) -> HttpResponse:
    rows = db().list_assets()
    for row in rows:
        row["url"] = _media_url(row["path"])
    return render(request, "assets.html", {**_base_context(request, "assets"), "rows": rows})


def youtube(request: HttpRequest) -> HttpResponse:
    return render(request, "youtube.html", {**_base_context(request, "youtube"), "rows": db().list_uploads()})


def quality(request: HttpRequest) -> HttpResponse:
    rows = db().list_quality_checks()
    return render(request, "quality.html", {**_base_context(request, "quality"), "rows": rows})


def jobs(request: HttpRequest) -> HttpResponse:
    ordered = sorted(JOBS.values(), key=lambda j: j.started_at, reverse=True)
    return render(request, "jobs.html", {**_base_context(request, "jobs"), "jobs": ordered})


def story_detail(request: HttpRequest, story_id: str) -> HttpResponse:
    manifest = _load(story_id)
    checkpoint = stages.resume_point(manifest)
    checklist = [(label, stages.reached(checkpoint, status)) for label, status in CHECKLIST]
    script = manifest.script.data
    scenes = []
    for production in manifest.scenes:
        scene = next((s for s in script.scenes if s.scene_number == production.scene_number), None) if script else None
        scenes.append({"number": production.scene_number, "narration": scene.narration if scene else "",
                       "beat": scene.beat if scene else "", "image": _media_url(production.image.path if production.image else None),
                       "audio": _media_url(production.audio.path if production.audio else None),
                       "duration": production.audio.duration_seconds if production.audio else None,
                       "error": production.error})
    return render(request, "story.html", {
        **_base_context(request, "stories"), "m": manifest, "checklist": checklist, "scenes": scenes,
        "video_url": _media_url(manifest.video.path), "thumb_url": _media_url(manifest.thumbnail.path),
        "references": [{**r, "url": _media_url(r["path"])} for r in manifest.character_references],
        "jobs": [j for j in JOBS.values() if j.story_id == story_id],
        "manifest_json": json.dumps(manifest.model_dump(mode="json", exclude={"script": {"data"}}), indent=2,
                                    ensure_ascii=False)[:20000],
        "awaiting_approval": manifest.status is StoryStatus.QUALITY_CHECKED and not manifest.approval.approved,
    })


@require_POST
def story_action(request: HttpRequest, story_id: str, action: str) -> HttpResponse:
    _load(story_id)
    if action == "approve":
        from kids_story_factory.pipeline.context import ProductionContext
        from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

        ctx = ProductionContext.build(pipeline_settings())
        PipelineOrchestrator(ctx).approve(story_id, by=request.POST.get("by") or "dashboard",
                                          notes=request.POST.get("notes", ""), script=request.POST.get("script") == "1")
        return redirect("story", story_id=story_id)
    if action not in ACTIONS:
        raise Http404("unknown action")
    start_job(story_id, action)
    return redirect("story", story_id=story_id)


def media(request: HttpRequest, relative: str) -> FileResponse:
    root = pipeline_settings().path(pipeline_settings().paths.output).resolve()
    target = (root / relative).resolve()
    if root not in target.parents or not target.is_file():
        raise Http404("file not found")
    content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target.open("rb"), content_type=content_type)
