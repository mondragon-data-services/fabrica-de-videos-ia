"""Standalone videos ("vídeo avulso"): a finished video made outside the factory, published on the same channel.

Nothing is generated: the operator picks the file, writes title/description, watches it, approves, and the
upload follows the same guarantees as a story upload — never in DEV, only after approval, always private
first, the idempotency marker persisted before the upload starts and the video id right after it, and after a
crash mid-upload the channel is searched for the marker instead of uploading again.

Each video lives in data/standalone/<id>/ (record.json + a copy of the video and the optional thumbnail).
Technical lessons (kind "aula") are big files that stay where they were edited: the record points at them and
the hash taken at registration guarantees that what goes to YouTube is exactly what was approved.

Lesson package (<lessons.root>/<lesson>/<lessons.package_dir>/youtube.json):
    {"title": "...", "description": "...", "tags": ["..."], "video": "aula.mp4", "thumbnail": "capa.jpg",
     "captions": "legendas.pt-BR.srt",
     "chapters": [{"start": "00:00", "title": "Introdução"}, {"start": "01:25", "title": "..."}]}
"video" defaults to the only video file of the folder, "thumbnail" to capa.jpg / thumbnail.jpg and "captions" to
the only .srt file (uploaded as the video's caption track).

Instagram Reels is an optional second destination of the same record: a vertical version can be attached, the
caption is written and approved on its own, and the post follows the same guarantees (never in DEV, only after
approval, the exact approved file, never twice). Instagram has no private mode: publishing is public at once.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from kids_story_factory.config import Mode, Settings
from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.pipeline.retry import ProviderError, call_with_retry
from kids_story_factory.utils import atomic_write_json, read_json, sha256_file, utc_now_iso
from kids_story_factory.youtube.metadata import DESCRIPTION_MAX_BYTES, TAGS_MAX_CHARS, TITLE_MAX, clean_title

logger = get_logger(__name__)
STAGE = "upload_youtube"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
THUMBNAIL_EXTENSIONS = {".jpg", ".jpeg", ".png"}
THUMBNAIL_MAX_BYTES = 2 * 1024 * 1024  # YouTube limit for custom thumbnails
# YouTube categories that make sense for this channel's one-off videos (id -> label shown in the app)
CATEGORIES = {"22": "Pessoas e blogs", "17": "Esportes", "2": "Autos e veículos", "19": "Viagens e eventos",
              "24": "Entretenimento", "27": "Educação", "28": "Ciência e tecnologia", "10": "Música"}
PRIVACY = ("private", "unlisted", "public")
INSTAGRAM_STAGE = "publish_instagram"
REELS_EXTENSIONS = {".mp4", ".mov"}  # containers Instagram accepts for Reels
INSTAGRAM_IN_FLIGHT = ("UPLOADING", "PROCESSING", "PUBLISHING")


class StandaloneError(RuntimeError):
    pass


class Chapter(BaseModel):
    start: float  # seconds
    title: str


def parse_timestamp(value: str | float | int) -> float:
    """'1:25', '01:02:03' or seconds -> seconds."""
    if isinstance(value, (int, float)):
        return float(value)
    parts = value.strip().split(":")
    if not 1 <= len(parts) <= 3 or not all(p.strip().replace(".", "", 1).isdigit() for p in parts):
        raise StandaloneError(f"horário de capítulo inválido: {value!r}")
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + float(part)
    return seconds


def format_timestamp(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"


class StandaloneVideo(BaseModel):
    id: str
    kind: Literal["avulso", "aula"] = "avulso"
    title: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    category_id: str = "22"
    made_for_kids: bool = False
    contains_synthetic_media: bool = False
    language: str = "pt-BR"
    chapters: list[Chapter] = Field(default_factory=list)
    footer: str = ""  # fixed text appended to the description (subscribe/like invitation)
    playlist_id: str = ""
    playlist_added: bool = False
    source_folder: str = ""  # lesson folder the package came from
    video_file: str = ""  # file name inside the record folder, or an absolute path for referenced lessons
    thumbnail_file: str | None = None
    captions_file: str | None = None  # SRT uploaded as the video's caption track
    original_name: str = ""
    duration_seconds: float = 0.0
    width: int = 0
    height: int = 0
    size_bytes: int = 0
    file_hash: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    created_by: str = ""
    approved: bool = False
    approved_by: str | None = None
    approved_at: str | None = None
    upload_state: Literal["NONE", "UPLOADING", "UPLOADED", "FAILED"] = "NONE"
    marker: str = ""
    video_id: str | None = None
    url: str | None = None
    privacy_status: str | None = None
    uploaded_at: str | None = None
    thumbnail_set: bool = False
    captions_set: bool = False
    failure_reason: str | None = None
    # Instagram Reels — optional second destination of the same video
    reels_file: str | None = None  # vertical version kept in the record folder; None = the main video goes as it is
    reels_hash: str = ""
    reels_duration_seconds: float = 0.0
    reels_width: int = 0
    reels_height: int = 0
    reels_size_bytes: int = 0
    instagram_caption: str = ""  # empty = title + description + hashtags from the tags
    no_service_cta: bool = False  # electoral / children / family content: the caption never gets the "this is a service" line
    instagram_cover_seconds: float = 0.0  # frame of the video used as the cover
    instagram_approved: bool = False
    instagram_approved_by: str | None = None
    instagram_approved_at: str | None = None
    instagram_state: Literal["NONE", "UPLOADING", "PROCESSING", "PUBLISHING", "PUBLISHED", "FAILED"] = "NONE"
    instagram_container_id: str | None = None
    instagram_media_id: str | None = None
    instagram_url: str | None = None
    instagram_published_at: str | None = None
    instagram_failure: str | None = None
    history: list[dict[str, str]] = Field(default_factory=list)

    @property
    def db_key(self) -> str:
        """Row of the shared youtube_uploads table (daily quota count + crash recovery)."""
        return f"avulso:{self.id}"

    def event(self, what: str, by: str = "") -> None:
        self.history.append({"at": utc_now_iso(), "event": what, "by": by})


class StandaloneStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.path("data/standalone")

    def folder(self, video_id: str) -> Path:
        return self.root / video_id

    def video_path(self, record: StandaloneVideo) -> Path:
        path = Path(record.video_file)
        return path if path.is_absolute() else self.folder(record.id) / record.video_file

    def thumbnail_path(self, record: StandaloneVideo) -> Path | None:
        return self.folder(record.id) / record.thumbnail_file if record.thumbnail_file else None

    def save(self, record: StandaloneVideo) -> StandaloneVideo:
        atomic_write_json(self.folder(record.id) / "record.json", record.model_dump(mode="json"))
        return record

    def load(self, video_id: str) -> StandaloneVideo | None:
        path = self.folder(video_id) / "record.json"
        if not path.exists():
            return None
        return StandaloneVideo.model_validate(read_json(path))

    def require(self, video_id: str) -> StandaloneVideo:
        record = self.load(video_id)
        if record is None:
            raise StandaloneError(f"vídeo avulso {video_id} não encontrado")
        return record

    def list(self) -> list[StandaloneVideo]:
        if not self.root.exists():
            return []
        records = [self.load(p.name) for p in self.root.iterdir() if (p / "record.json").exists()]
        return sorted((r for r in records if r), key=lambda r: r.created_at, reverse=True)

    def next_id(self) -> str:
        numbers = [int(m.group(1)) for p in (self.root.iterdir() if self.root.exists() else [])
                   if (m := re.fullmatch(r"AV(\d{3,})", p.name))]
        return f"AV{max(numbers, default=0) + 1:03d}"

    def create(self, source: Path, *, title: str, description: str = "", tags: list[str] | None = None,
               category_id: str = "22", made_for_kids: bool = False, contains_synthetic_media: bool = False,
               thumbnail: Path | None = None, by: str = "", original_name: str = "",
               move: bool = False, reference: bool = False, kind: Literal["avulso", "aula"] = "avulso",
               chapters: list[Chapter] | None = None, footer: str = "", playlist_id: str = "",
               language: str = "pt-BR", source_folder: str = "", captions: Path | None = None,
               no_service_cta: bool = False) -> StandaloneVideo:
        """Copy (or move) the video into the project — or, with reference=True, point at it where it is — and
        register it, after checking it is a real video."""
        from kids_story_factory.video.ffmpeg import probe, resolve_tools

        if not source.exists():
            raise StandaloneError(f"arquivo não encontrado: {source}")
        if source.suffix.lower() not in VIDEO_EXTENSIONS:
            raise StandaloneError(f"formato {source.suffix} não aceito (use {', '.join(sorted(VIDEO_EXTENSIONS))})")
        info = probe(resolve_tools(self.settings.ffmpeg_path, self.settings.ffprobe_path), source)
        stream = info.video
        if stream is None or info.duration <= 0:
            raise StandaloneError("o arquivo não tem imagem de vídeo")
        record = StandaloneVideo(id=self.next_id(), kind=kind, title=clean_title(title), description=description.strip(),
                                 tags=_unique([t.strip() for t in tags or [] if t.strip()]), category_id=category_id,
                                 made_for_kids=made_for_kids, contains_synthetic_media=contains_synthetic_media,
                                 language=language, chapters=chapters or [], footer=footer.strip(), no_service_cta=no_service_cta,
                                 playlist_id=playlist_id, source_folder=source_folder,
                                 original_name=original_name or source.name, duration_seconds=round(info.duration, 2),
                                 width=int(stream.get("width") or 0), height=int(stream.get("height") or 0),
                                 size_bytes=source.stat().st_size, created_by=by)
        record.marker = f"ksf:{record.db_key}:{record.created_at.replace(':', '').replace('-', '')}"
        errors = metadata_errors(record)
        if errors:
            raise StandaloneError("; ".join(errors))
        folder = self.folder(record.id)
        folder.mkdir(parents=True, exist_ok=True)
        if reference:
            target = source.resolve()
            record.video_file = str(target)
        else:
            target = folder / f"video{source.suffix.lower()}"
            if move:
                shutil.move(str(source), target)
            else:
                shutil.copy2(source, target)
            record.video_file = target.name
        record.file_hash = sha256_file(target)
        if thumbnail is not None:
            record.thumbnail_file = prepare_thumbnail(thumbnail, folder)
        if captions is not None:
            if captions.suffix.lower() != ".srt":
                raise StandaloneError("a legenda precisa ser um arquivo .srt")
            shutil.copy2(captions, folder / "captions.srt")
            record.captions_file = "captions.srt"
        record.event("criado", by)
        return self.save(record)

    def delete(self, video_id: str) -> None:
        record = self.require(video_id)
        if record.video_id or record.upload_state == "UPLOADING":
            raise StandaloneError("um vídeo que já foi para o YouTube não pode ser apagado daqui")
        if record.instagram_media_id or record.instagram_state in INSTAGRAM_IN_FLIGHT:
            raise StandaloneError("um vídeo que já foi para o Instagram não pode ser apagado daqui")
        shutil.rmtree(self.folder(video_id))


def prepare_thumbnail(source: Path, folder: Path) -> str:
    """JPEG 1280x720 under YouTube's 2 MB limit."""
    from PIL import Image

    if source.suffix.lower() not in THUMBNAIL_EXTENSIONS:
        raise StandaloneError("a capa precisa ser JPG ou PNG")
    target = folder / "thumbnail.jpg"
    with Image.open(source) as image:
        image = image.convert("RGB")
        image.thumbnail((1280, 720))
        for quality in (92, 85, 75, 65):
            image.save(target, "JPEG", quality=quality, optimize=True)
            if target.stat().st_size <= THUMBNAIL_MAX_BYTES:
                break
    return target.name


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [i for i in items if not (i.lower() in seen or seen.add(i.lower()))]  # type: ignore[func-returns-value]


def full_description(record: StandaloneVideo) -> str:
    """Description, YouTube chapters (a '00:00 Title' list), the fixed footer and the idempotency marker."""
    parts = [record.description]
    if record.chapters:
        parts.append("Capítulos:\n" + "\n".join(f"{format_timestamp(c.start)} {c.title}" for c in record.chapters))
    parts += [record.footer, record.marker]
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def chapter_errors(record: StandaloneVideo) -> list[str]:
    """YouTube only shows chapters when: first at 00:00, at least 3, each at least 10 s long."""
    chapters = record.chapters
    if not chapters:
        return []
    errors = []
    if chapters[0].start != 0:
        errors.append("o primeiro capítulo precisa começar em 00:00")
    if len(chapters) < 3:
        errors.append("o YouTube pede pelo menos 3 capítulos")
    ends = [c.start for c in chapters[1:]] + [record.duration_seconds or float("inf")]
    for chapter, end in zip(chapters, ends, strict=True):
        if not chapter.title.strip():
            errors.append(f"capítulo em {format_timestamp(chapter.start)} está sem título")
        if end - chapter.start < 10:
            errors.append(f"capítulo “{chapter.title}” tem menos de 10 segundos ou está fora de ordem")
    return errors


def metadata_errors(record: StandaloneVideo) -> list[str]:
    errors = chapter_errors(record)
    if not record.title.strip():
        errors.append("o título está vazio")
    if len(record.title) > TITLE_MAX:
        errors.append(f"o título passa de {TITLE_MAX} caracteres")
    if re.search(r"[<>]", record.title + record.description):
        errors.append("título e descrição não podem ter os sinais < ou >")
    if len(full_description(record).encode("utf-8")) > DESCRIPTION_MAX_BYTES:
        errors.append("a descrição está longa demais")
    if sum(len(t) for t in record.tags) > TAGS_MAX_CHARS:
        errors.append(f"as palavras-chave passam de {TAGS_MAX_CHARS} caracteres")
    if not record.category_id.isdigit():
        errors.append("categoria inválida")
    return errors


def api_body(record: StandaloneVideo, privacy_status: str) -> dict:
    return {
        "snippet": {"title": record.title, "description": full_description(record), "tags": record.tags,
                    "categoryId": record.category_id, "defaultLanguage": record.language,
                    "defaultAudioLanguage": record.language},
        "status": {"privacyStatus": privacy_status, "selfDeclaredMadeForKids": record.made_for_kids,
                   "containsSyntheticMedia": record.contains_synthetic_media, "embeddable": True,
                   "license": "youtube"},
    }


def approve(store: StandaloneStore, video_id: str, *, by: str) -> StandaloneVideo:
    record = store.require(video_id)
    if not record.approved:
        record.approved, record.approved_by, record.approved_at = True, by, utc_now_iso()
        record.event("aprovado", by)
        store.save(record)
    return record


def upload_guard(settings: Settings, store: StandaloneStore, record: StandaloneVideo) -> list[str]:
    reasons = []
    if settings.mode is Mode.DEV:
        reasons.append("DEV mode never publishes")
    if not settings.pipeline.enable_upload:
        reasons.append("pipeline.enable_upload is false")
    if not record.approved:
        reasons.append("approval pending (run: standalone-approve)")
    path = store.video_path(record)
    if not path.exists() or sha256_file(path) != record.file_hash:
        reasons.append("video file missing or modified since it was registered")
    reasons.extend(metadata_errors(record))
    return reasons


def upload(ctx, store: StandaloneStore, video_id: str, *, force_reupload: bool = False) -> StandaloneVideo:  # noqa: ANN001
    """Upload as private. Idempotent: a known video id is never uploaded again."""
    record = store.require(video_id)
    if record.video_id:
        log_event(logger, "video already uploaded; skipping upload", story_id=record.db_key, stage=STAGE,
                  youtube_video_id=record.video_id)
        return record
    reasons = upload_guard(ctx.settings, store, record)
    if reasons:
        raise StandaloneError("upload blocked: " + "; ".join(reasons))
    provider = ctx.providers.youtube

    if record.upload_state == "UPLOADING":
        found = call_with_retry(lambda: provider.find_video_by_marker(record.marker), ctx.retry_policy,
                                logger=logger, operation="find previous upload", story_id=record.db_key)
        if found:
            log_event(logger, "recovered video id from interrupted upload", story_id=record.db_key, stage=STAGE,
                      youtube_video_id=found)
            return _record_success(ctx, store, record, found, "private")
        if not force_reupload:
            raise StandaloneError(f"a previous upload of {record.id} was interrupted and no video with marker "
                                  f"{record.marker} was found. Check YouTube Studio, then re-run with --force-reupload.")

    record.upload_state, record.failure_reason = "UPLOADING", None
    ctx.db.upsert_upload(record.db_key, marker=record.marker, state="UPLOADING", video_hash=record.file_hash,
                         privacy_status="private")
    store.save(record)

    last = [-1]

    def progress(fraction: float) -> None:
        pct = int(fraction * 100)
        if pct // 10 != last[0] // 10:
            last[0] = pct
            log_event(logger, f"upload {pct}%", story_id=record.db_key, stage=STAGE)

    try:
        result = provider.upload_video(store.video_path(record), api_body(record, "private"),
                                       chunk_size_bytes=ctx.settings.youtube.chunk_size_mb * 1024 * 1024,
                                       progress=progress)
    except ProviderError as exc:
        if exc.status_code is not None and 400 <= exc.status_code < 500:
            # Definitive rejection: the resumable session never completed, a retry may upload again
            record.upload_state, record.failure_reason = "FAILED", str(exc)[:500]
            ctx.db.upsert_upload(record.db_key, state="FAILED", failure_reason=str(exc)[:500])
            store.save(record)
        else:
            ctx.db.upsert_upload(record.db_key, failure_reason=str(exc)[:500])
        raise
    except Exception as exc:
        # Unknown outcome: stays UPLOADING so the next run searches the channel for the marker first
        ctx.db.upsert_upload(record.db_key, failure_reason=str(exc)[:500])
        raise
    record = _record_success(ctx, store, record, result.video_id, result.privacy_status or "private")

    thumb = store.thumbnail_path(record)
    if thumb is not None and thumb.exists() and not record.thumbnail_set:
        try:
            call_with_retry(lambda: provider.set_thumbnail(record.video_id or "", thumb), ctx.retry_policy,
                            logger=logger, operation="thumbnail upload", story_id=record.db_key)
            record.thumbnail_set = True
            store.save(record)
        except ProviderError as exc:
            # Custom thumbnails need a verified channel; not fatal for the video itself
            log_event(logger, f"thumbnail not set: {exc}", 30, story_id=record.db_key, stage=STAGE)
    captions = store.folder(record.id) / record.captions_file if record.captions_file else None
    if captions is not None and captions.exists() and not record.captions_set:
        try:
            call_with_retry(lambda: provider.upload_captions(record.video_id or "", captions, record.language,
                                                             "Português"), ctx.retry_policy, logger=logger,
                            operation="captions upload", story_id=record.db_key)
            record.captions_set = True
            store.save(record)
        except (ProviderError, NotImplementedError) as exc:
            log_event(logger, f"captions not uploaded: {exc}", 30, story_id=record.db_key, stage=STAGE)
    if record.playlist_id and not record.playlist_added:
        try:
            call_with_retry(lambda: provider.add_to_playlist(record.video_id or "", record.playlist_id),
                            ctx.retry_policy, logger=logger, operation="playlist insert", story_id=record.db_key)
            record.playlist_added = True
            store.save(record)
        except ProviderError as exc:
            log_event(logger, f"playlist insert failed: {exc}", 30, story_id=record.db_key, stage=STAGE)
    return record


def _record_success(ctx, store: StandaloneStore, record: StandaloneVideo, video_id: str,  # noqa: ANN001
                    privacy: str) -> StandaloneVideo:
    record.video_id, record.url = video_id, f"https://www.youtube.com/watch?v={video_id}"
    record.upload_state, record.privacy_status, record.uploaded_at = "UPLOADED", privacy, utc_now_iso()
    record.event(f"enviado ao YouTube ({privacy})")
    ctx.db.upsert_upload(record.db_key, video_id=video_id, url=record.url, state="UPLOADED", privacy_status=privacy)
    store.save(record)
    log_event(logger, f"uploaded as {privacy}", story_id=record.db_key, stage=STAGE, youtube_video_id=video_id)
    return record


def set_privacy(ctx, store: StandaloneStore, video_id: str, privacy_status: str, *, by: str) -> StandaloneVideo:  # noqa: ANN001
    if privacy_status not in PRIVACY:
        raise StandaloneError(f"invalid privacy {privacy_status!r}")
    record = store.require(video_id)
    if not record.video_id:
        raise StandaloneError(f"{record.id} has no YouTube video yet")
    if privacy_status != "private" and not record.approved:
        raise StandaloneError("only approved videos can be made visible")
    record.privacy_status = ctx.providers.youtube.set_privacy(record.video_id, privacy_status)
    record.event(f"visibilidade: {record.privacy_status}", by)
    ctx.db.upsert_upload(record.db_key, privacy_status=record.privacy_status)
    store.save(record)
    log_event(logger, f"YouTube privacy set to {record.privacy_status} by {by}", story_id=record.db_key,
              stage="set_youtube_privacy", youtube_video_id=record.video_id)
    return record


# ------------------------------------------------------------------------------------------- Instagram Reels


def instagram_source(store: StandaloneStore, record: StandaloneVideo) -> tuple[Path, str]:
    """(file, hash at registration) that goes to Instagram: the vertical version when attached, else the main video."""
    if record.reels_file:
        return store.folder(record.id) / record.reels_file, record.reels_hash
    return store.video_path(record), record.file_hash


def instagram_shape(record: StandaloneVideo) -> tuple[float, int, int, int]:
    """(duration, width, height, size in bytes) of the file that goes to Instagram."""
    if record.reels_file:
        return record.reels_duration_seconds, record.reels_width, record.reels_height, record.reels_size_bytes
    return record.duration_seconds, record.width, record.height, record.size_bytes


def _instagram_editable(record: StandaloneVideo) -> None:
    if record.instagram_media_id:
        raise StandaloneError("este vídeo já foi publicado no Instagram")
    if record.instagram_state in INSTAGRAM_IN_FLIGHT:
        raise StandaloneError("a postagem no Instagram está em andamento; espere terminar")


def _instagram_changed(record: StandaloneVideo) -> None:
    """What was approved is no longer what would be posted: ask for the approval again."""
    record.instagram_approved, record.instagram_approved_by, record.instagram_approved_at = False, None, None
    if record.instagram_state == "FAILED":
        record.instagram_state, record.instagram_failure, record.instagram_container_id = "NONE", None, None


def set_reels(store: StandaloneStore, video_id: str, source: Path, *, by: str = "", move: bool = False) -> StandaloneVideo:
    """Attach the vertical (9:16) version that goes to Instagram instead of the main video."""
    from kids_story_factory.video.ffmpeg import probe, resolve_tools

    record = store.require(video_id)
    _instagram_editable(record)
    if not source.exists():
        raise StandaloneError(f"arquivo não encontrado: {source}")
    if source.suffix.lower() not in REELS_EXTENSIONS:
        raise StandaloneError("o Instagram aceita vídeo MP4 ou MOV")
    info = probe(resolve_tools(store.settings.ffmpeg_path, store.settings.ffprobe_path), source)
    stream = info.video
    if stream is None or info.duration <= 0:
        raise StandaloneError("o arquivo não tem imagem de vídeo")
    folder = store.folder(record.id)
    for old in folder.glob("reels.*"):
        old.unlink()
    target = folder / f"reels{source.suffix.lower()}"
    if move:
        shutil.move(str(source), target)
    else:
        shutil.copy2(source, target)
    record.reels_file, record.reels_hash = target.name, sha256_file(target)
    record.reels_duration_seconds = round(info.duration, 2)
    record.reels_width, record.reels_height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    record.reels_size_bytes = target.stat().st_size
    _instagram_changed(record)
    record.event("versão vertical para o Instagram anexada", by)
    return store.save(record)


def remove_reels(store: StandaloneStore, video_id: str, *, by: str = "") -> StandaloneVideo:
    record = store.require(video_id)
    _instagram_editable(record)
    if record.reels_file:
        (store.folder(record.id) / record.reels_file).unlink(missing_ok=True)
    record.reels_file, record.reels_hash, record.reels_duration_seconds = None, "", 0.0
    record.reels_width = record.reels_height = record.reels_size_bytes = 0
    _instagram_changed(record)
    record.event("versão vertical para o Instagram removida", by)
    return store.save(record)


def set_instagram_text(store: StandaloneStore, video_id: str, *, caption: str, cover_seconds: float = 0.0,
                       by: str = "") -> StandaloneVideo:
    record = store.require(video_id)
    _instagram_editable(record)
    caption, cover_seconds = caption.strip(), max(0.0, float(cover_seconds))
    if caption == record.instagram_caption and cover_seconds == record.instagram_cover_seconds:
        return record
    record.instagram_caption, record.instagram_cover_seconds = caption, cover_seconds
    _instagram_changed(record)
    record.event("legenda do Instagram editada", by)
    return store.save(record)


def default_instagram_caption(record: StandaloneVideo) -> str:
    """Title, description and the tags as hashtags — the starting point the operator edits."""
    hashtags = [h for h in ("#" + re.sub(r"\W", "", tag) for tag in record.tags) if len(h) > 1][:8]
    return "\n\n".join(part for part in (record.title, record.description, " ".join(hashtags)) if part.strip())


def instagram_caption_text(settings: Settings, record: StandaloneVideo) -> str:
    """The caption exactly as it is posted: the invitation to like and follow, and the line offering this kind of
    video as a service, are each added when the text has none."""
    caption = record.instagram_caption.strip() or default_instagram_caption(record)
    footer = settings.instagram.caption_footer.strip()
    if footer and not any(marker in caption.lower() for marker in settings.instagram.follow_markers):
        caption = f"{caption}\n\n{footer}"
    service = settings.instagram.service_footer.strip()
    if service and not record.no_service_cta and not any(marker in caption.lower() for marker in settings.app.service_cta_markers):
        caption = f"{caption}\n\n{service}"
    return caption


def _in_cloud(settings: Settings, store: StandaloneStore, record: StandaloneVideo, path: Path) -> bool:
    """Videos live in the cloud archive: a file that is not on this computer is still there to be used
    (the task that needs it downloads it first)."""
    if settings.cloud.provider == "none":
        return False
    from kids_story_factory import cloud

    return cloud.in_cloud(settings, cloud.standalone_items(store, record), path)


def instagram_errors(settings: Settings, store: StandaloneStore, record: StandaloneVideo) -> list[str]:
    """What stops this video from being accepted as a Reel (plain language, shown to the operator)."""
    cfg = settings.instagram
    errors = []
    path, _ = instagram_source(store, record)
    duration, _, _, size = instagram_shape(record)
    if not path.exists() and not _in_cloud(settings, store, record, path):
        errors.append("o arquivo do vídeo não foi encontrado")
    if path.suffix.lower() not in REELS_EXTENSIONS:
        errors.append("o Instagram aceita vídeo MP4 ou MOV; anexe uma versão nesse formato")
    if duration < cfg.min_duration_seconds:
        errors.append(f"o vídeo precisa ter pelo menos {cfg.min_duration_seconds:g} segundos")
    if duration > cfg.max_duration_seconds:
        errors.append(f"o vídeo passa de {cfg.max_duration_seconds / 60:g} minutos, o máximo de um Reels")
    if size > cfg.max_file_mb * 1024 * 1024:
        errors.append(f"o arquivo passa de {cfg.max_file_mb:g} MB, o máximo que o Instagram aceita")
    caption = instagram_caption_text(settings, record)
    if len(caption) > cfg.caption_max_chars:
        errors.append(f"a legenda tem {len(caption)} caracteres; o Instagram aceita até {cfg.caption_max_chars}")
    if len(re.findall(r"(?<!\w)#\w+", caption)) > cfg.max_hashtags:
        errors.append(f"a legenda passa de {cfg.max_hashtags} hashtags")
    if len(re.findall(r"(?<!\w)@\w+", caption)) > cfg.max_mentions:
        errors.append(f"a legenda passa de {cfg.max_mentions} menções (@)")
    if record.instagram_cover_seconds > duration:
        errors.append("o segundo escolhido para a capa fica depois do fim do vídeo")
    return errors


def instagram_warnings(record: StandaloneVideo) -> list[str]:
    _, width, height, _ = instagram_shape(record)
    if width >= height:
        return ["O vídeo está deitado: no Reels ele aparece pequeno, com faixas em cima e embaixo. "
                "Se tiver a versão em pé (9:16), anexe aqui."]
    return []


def approve_instagram(store: StandaloneStore, video_id: str, *, by: str) -> StandaloneVideo:
    record = store.require(video_id)
    if not record.instagram_approved:
        record.instagram_approved, record.instagram_approved_by = True, by
        record.instagram_approved_at = utc_now_iso()
        record.event("aprovado para o Instagram", by)
        store.save(record)
    return record


def instagram_guard(settings: Settings, store: StandaloneStore, record: StandaloneVideo) -> list[str]:
    reasons = []
    if settings.mode is Mode.DEV:
        reasons.append("DEV mode never publishes")
    if not settings.pipeline.enable_upload:
        reasons.append("pipeline.enable_upload is false")
    if not record.instagram_approved:
        reasons.append("approval pending (run: standalone-instagram-approve)")
    path, registered_hash = instagram_source(store, record)
    if not path.exists() or sha256_file(path) != registered_hash:
        reasons.append("video file missing or modified since it was registered")
    reasons.extend(instagram_errors(settings, store, record))
    return list(dict.fromkeys(reasons))


def _instagram_arrived(provider, container_id: str, grace_seconds: float, poll_seconds: float,  # noqa: ANN001
                       ) -> tuple[bool, str]:
    """(file arrived, last status detail): keep asking the container for a while after an upload error."""
    deadline, detail = time.monotonic() + grace_seconds, ""
    while True:
        try:
            status, detail = provider.container_status(container_id)
        except ProviderError:
            status = ""
        if status in ("FINISHED", "PUBLISHED"):
            return True, detail
        if status in ("ERROR", "EXPIRED") or time.monotonic() >= deadline:
            return False, detail
        time.sleep(max(poll_seconds, 0.01))


def _instagram_fail(store: StandaloneStore, record: StandaloneVideo, reason: str) -> None:
    """Nothing was posted and the container is useless: the next attempt starts a fresh one."""
    record.instagram_state, record.instagram_failure, record.instagram_container_id = "FAILED", reason[:500], None
    store.save(record)


def _instagram_done(ctx, store: StandaloneStore, record: StandaloneVideo, media_id: str,  # noqa: ANN001
                    url: str = "") -> StandaloneVideo:
    provider = ctx.providers.instagram
    if not url and not media_id.startswith("container:"):
        try:
            url = str(call_with_retry(lambda: provider.media_info(media_id), ctx.retry_policy, logger=logger,
                                      operation="instagram media info", story_id=record.db_key).get("permalink") or "")
        except ProviderError as exc:  # the post exists; only its link could not be read
            log_event(logger, f"instagram permalink not read: {exc}", 30, story_id=record.db_key, stage=INSTAGRAM_STAGE)
    record.instagram_media_id = media_id
    profile = ctx.settings.instagram.username.strip().lstrip("@")
    record.instagram_url = url or (f"https://www.instagram.com/{profile}/" if profile else "https://www.instagram.com/")
    record.instagram_state, record.instagram_failure = "PUBLISHED", None
    record.instagram_published_at = utc_now_iso()
    record.event("publicado no Instagram (Reels)")
    store.save(record)
    log_event(logger, "published on Instagram", story_id=record.db_key, stage=INSTAGRAM_STAGE,
              instagram_media_id=media_id)
    return record


def _instagram_recover(ctx, store: StandaloneStore, record: StandaloneVideo, caption: str) -> StandaloneVideo:  # noqa: ANN001
    """Instagram says the container was published but the media id was never saved: find the post by its caption."""
    try:
        posts = call_with_retry(lambda: ctx.providers.instagram.recent_media(10), ctx.retry_policy, logger=logger,
                                operation="instagram recent media", story_id=record.db_key)
    except ProviderError:
        posts = []
    match = next((p for p in posts if str(p.get("caption") or "").strip() == caption.strip()), None)
    log_event(logger, "recovered Instagram post from an interrupted run", story_id=record.db_key, stage=INSTAGRAM_STAGE)
    if match is None:
        return _instagram_done(ctx, store, record, f"container:{record.instagram_container_id}")
    return _instagram_done(ctx, store, record, str(match["id"]), str(match.get("permalink") or ""))


def _staged_name(store: StandaloneStore, record: StandaloneVideo) -> str:
    path, registered_hash = instagram_source(store, record)
    return f"{record.id}-{registered_hash[:12]}{path.suffix.lower()}"


def publish_instagram(ctx, store: StandaloneStore, video_id: str) -> StandaloneVideo:  # noqa: ANN001
    """Post the video as a Reel. Idempotent: a published record is never posted again, and after a crash the
    container is asked what happened before anything is sent again."""
    try:
        return _instagram_run(ctx, store, video_id)
    finally:  # the hosted copy only has to live until Instagram finished with it
        staging, latest = ctx.providers.staging, store.load(video_id)
        if staging is not None and latest is not None and latest.instagram_state in ("PUBLISHED", "FAILED"):
            staging.remove(_staged_name(store, latest))


def _instagram_run(ctx, store: StandaloneStore, video_id: str) -> StandaloneVideo:  # noqa: ANN001
    record = store.require(video_id)
    if record.instagram_media_id:
        log_event(logger, "already on Instagram; skipping", story_id=record.db_key, stage=INSTAGRAM_STAGE,
                  instagram_media_id=record.instagram_media_id)
        return record
    reasons = instagram_guard(ctx.settings, store, record)
    if reasons:
        raise StandaloneError("Instagram blocked: " + "; ".join(reasons))
    cfg, provider, policy, key = ctx.settings.instagram, ctx.providers.instagram, ctx.retry_policy, record.db_key
    caption = instagram_caption_text(ctx.settings, record)
    path, _ = instagram_source(store, record)

    def status_of(container_id: str) -> str:
        return call_with_retry(lambda: provider.container_status(container_id), policy, logger=logger,
                               operation="instagram container status", story_id=key)[0]

    container = record.instagram_container_id
    if container and record.instagram_state in ("PROCESSING", "PUBLISHING"):
        # a previous run stopped after the file arrived: ask Instagram instead of sending it again
        status = status_of(container)
        if status == "PUBLISHED":
            return _instagram_recover(ctx, store, record, caption)
        if status not in ("FINISHED", "IN_PROGRESS"):
            container = None
    else:
        container = None  # the file never arrived whole; an unpublished container never becomes a post

    if container is None:
        try:
            quota = call_with_retry(provider.publishing_quota, policy, logger=logger,
                                    operation="instagram publishing limit", story_id=key)
        except ProviderError:
            quota = {}
        if quota.get("total") and quota["used"] >= quota["total"]:
            raise StandaloneError(f"o Instagram já recebeu {quota['used']} publicações nas últimas 24 horas; "
                                  "tente de novo mais tarde")
        staging, video_url = ctx.providers.staging, None
        if staging is not None:  # Instagram downloads the file itself: no size or time limit on our side
            from kids_story_factory.staging import StagingError

            log_event(logger, "hosting the video for Instagram to download", story_id=key, stage=INSTAGRAM_STAGE)
            try:
                video_url = staging.stage(path, _staged_name(store, record))
            except StagingError as exc:
                _instagram_fail(store, record, str(exc))
                raise StandaloneError(str(exc)) from exc
        try:
            container = call_with_retry(
                lambda: provider.create_reel_container(caption=caption, share_to_feed=cfg.share_to_feed,
                                                       thumb_offset_ms=int(record.instagram_cover_seconds * 1000),
                                                       video_url=video_url),
                policy, logger=logger, operation="instagram create container", story_id=key)
        except ProviderError as exc:
            _instagram_fail(store, record, str(exc))
            raise
        record.instagram_container_id, record.instagram_failure = container, None
        record.instagram_state = "PROCESSING" if video_url else "UPLOADING"
        store.save(record)
        last = [-1]

        def progress(fraction: float) -> None:
            pct = int(fraction * 100)
            if pct // 10 != last[0] // 10:
                last[0] = pct
                log_event(logger, f"instagram upload {pct}%", story_id=key, stage=INSTAGRAM_STAGE)

        try:
            if video_url is None:
                provider.upload_video(container, path, progress=progress)
        except ProviderError as exc:
            # the upload host may answer with an error although the file arrived: the container is the truth
            arrived, detail = _instagram_arrived(provider, container, cfg.upload_grace_seconds, cfg.poll_seconds)
            if not arrived:
                hint = (" O Instagram não processou o vídeo a tempo por este envio direto; costuma acontecer com "
                        "vídeo longo ou pesado. Tente uma versão mais leve.") if "ProcessingFailed" in str(exc) else ""
                _instagram_fail(store, record, f"{exc} — {detail}.{hint}" if detail else f"{exc}.{hint}")
                raise
            log_event(logger, f"upload answered with an error but the file arrived: {exc}", 30, story_id=key,
                      stage=INSTAGRAM_STAGE)
        record.instagram_state = "PROCESSING"
        store.save(record)

    deadline = time.monotonic() + cfg.processing_timeout_minutes * 60
    while True:  # Instagram transcodes the video before it can be published
        status = status_of(container)
        if status == "PUBLISHED":
            return _instagram_recover(ctx, store, record, caption)
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            try:  # the container says why (format, download of the hosted file, etc.)
                detail = provider.container_status(container)[1]
            except ProviderError:
                detail = ""
            _instagram_fail(store, record, f"Instagram refused the video ({status}) {detail}".strip())
            raise StandaloneError(f"o Instagram recusou o vídeo ({status}); confira o formato e tente de novo. {detail}".strip())
        if time.monotonic() >= deadline:
            raise StandaloneError("o Instagram ainda está processando o vídeo; tente de novo em alguns minutos "
                                  "(o envio não se repete)")
        time.sleep(cfg.poll_seconds)

    record.instagram_state = "PUBLISHING"  # persisted before the only call that creates the post
    store.save(record)
    try:
        media_id = provider.publish(container)
    except ProviderError as exc:
        # the answer was refused or lost: the container tells whether the post exists
        try:
            status = provider.container_status(container)[0]
        except ProviderError:
            status = ""
        if status == "PUBLISHED":
            return _instagram_recover(ctx, store, record, caption)
        record.instagram_failure = str(exc)[:500]
        store.save(record)
        raise
    return _instagram_done(ctx, store, record, media_id)


# ------------------------------------------------------------------------------------------- technical lessons


@dataclass(frozen=True)
class LessonFolder:
    """One subfolder of lessons.root: a recording being edited, or a finished package ready to import."""

    folder: Path
    package: Path | None      # the youtube.json when the edit is finished
    record_id: str | None     # standalone record already created from it
    title: str = ""
    error: str = ""

    @property
    def name(self) -> str:
        return self.folder.name


def lessons_root(settings: Settings) -> Path:
    return settings.path(settings.lessons.root)


def scan_lessons(settings: Settings, store: StandaloneStore) -> list[LessonFolder]:
    root = lessons_root(settings)
    if not root.is_dir():
        return []
    imported = {r.source_folder: r.id for r in store.list() if r.source_folder}
    found = []
    for folder in sorted((p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))),
                         key=lambda p: p.name, reverse=True):
        package = folder / settings.lessons.package_dir / "youtube.json"
        title, error = "", ""
        if package.exists():
            try:
                title = str(json.loads(package.read_text(encoding="utf-8")).get("title") or "")
            except (OSError, ValueError) as exc:
                error = f"youtube.json ilegível: {exc}"
        found.append(LessonFolder(folder=folder, package=package if package.exists() else None,
                                  record_id=imported.get(str(folder.resolve())), title=title, error=error))
    return found


def _package_file(package_dir: Path, name: str | None, extensions: set[str], defaults: tuple[str, ...]) -> Path | None:
    if name:
        path = package_dir / name
        if not path.exists():
            raise StandaloneError(f"arquivo {name} não encontrado em {package_dir}")
        return path
    for default in defaults:
        if (package_dir / default).exists():
            return package_dir / default
    candidates = [p for p in package_dir.iterdir() if p.suffix.lower() in extensions]
    if len(candidates) == 1:
        return candidates[0]
    return None


def import_lesson(settings: Settings, store: StandaloneStore, folder: Path, *, by: str = "") -> StandaloneVideo:
    """Register a finished lesson package for review (the video is referenced where it is, not copied)."""
    cfg = settings.lessons
    folder = folder.resolve()
    existing = next((r for r in store.list() if r.source_folder == str(folder)), None)
    if existing is not None:
        return existing
    package_dir = folder / cfg.package_dir
    meta_path = package_dir / "youtube.json"
    if not meta_path.exists():
        raise StandaloneError(f"a edição desta aula ainda não está pronta ({meta_path} não existe)")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise StandaloneError(f"youtube.json ilegível: {exc}") from exc
    video = _package_file(package_dir, meta.get("video"), VIDEO_EXTENSIONS, ())
    if video is None:
        raise StandaloneError(f"nenhum vídeo (ou mais de um) em {package_dir}; indique qual em \"video\"")
    thumbnail = _package_file(package_dir, meta.get("thumbnail"), THUMBNAIL_EXTENSIONS,
                              ("capa.jpg", "capa.png", "thumbnail.jpg", "thumbnail.png"))
    captions = _package_file(package_dir, meta.get("captions"), {".srt"}, ())
    chapters = [Chapter(start=parse_timestamp(c["start"]), title=str(c["title"]).strip())
                for c in meta.get("chapters") or []]
    return store.create(video, title=meta.get("title") or folder.name, description=meta.get("description") or "",
                        tags=list(meta.get("tags") or []) + cfg.default_tags,
                        category_id=str(meta.get("category_id") or cfg.category_id),
                        made_for_kids=bool(meta.get("made_for_kids", False)),
                        contains_synthetic_media=bool(meta.get("contains_synthetic_media", False)),
                        thumbnail=thumbnail, by=by, original_name=video.name, reference=True, kind="aula",
                        chapters=chapters, footer=meta.get("footer", cfg.description_footer),
                        playlist_id=meta.get("playlist_id", cfg.playlist_id),
                        language=meta.get("language") or cfg.language, source_folder=str(folder), captions=captions)
