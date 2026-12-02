"""Video archive in the cloud (Azure Blob Storage): a copy of every finished video outside this computer.

What goes up, each under its own folder of the `videos` container:
  historias/<ID>/ and documentarios/<ID>/ — final video, thumbnail, script and manifest of a produced story
  avulsos/<AV>/ and aulas/<AV>/           — standalone videos and lessons: video, Reels version, cover, captions, record
  downloads/<YT>/                         — videos (or sound) saved from YouTube links: media file, cover, record
  <prefix>/...                            — extra folders listed in cloud.extra (finished clips rendered outside the app)

The cloud is where videos LIVE (cloud.keep_local_videos: false, when the cloud is on): a video file exists on
this computer only while a task needs it. After it is in the cloud and checked identical (same size and sha256),
the local file is deleted; a task that needs it again downloads it first (`restore`), and the app plays it
straight from the cloud through a link that expires. Small files (cover, script, captions, records) stay local.
Uploads are idempotent — a file already in the cloud with the same content is skipped — and the local index
(data/cloud_archive.json) remembers what went up, so the app can show it without calling Azure.

Access: no keys. The storage account only accepts Microsoft Entra ID logins (infra/videos/storage.bicep); this
module uses the Azure CLI login of this computer (`az login`).
"""

from __future__ import annotations

import hashlib
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger, register_secrets
from kids_story_factory.utils import atomic_write_json, read_json

logger = get_logger(__name__)

CONTENT_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".png": "image/png", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".mp3": "audio/mpeg", ".srt": "application/x-subrip", ".json": "application/json",
                 ".yaml": "application/yaml", ".txt": "text/plain"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
STORY_FILES = (("video/final_video.mp4", "final_video.mp4"), ("thumbnail/thumbnail.png", "thumbnail.png"),
               ("script.json", "script.json"))


class CloudError(RuntimeError):
    """The cloud archive could not be reached or refused the operation (plain reason, shown to the operator)."""


# ------------------------------------------------------------------------------------------------- stores
class CloudStore(ABC):
    name: str = "cloud"

    @abstractmethod
    def head(self, blob: str) -> dict[str, Any] | None:
        """{"size", "sha256"} of a stored file, or None when it is not there."""

    @abstractmethod
    def put(self, path: Path, blob: str, sha256: str) -> None:
        """Store the file under that name (replacing an older one)."""

    @abstractmethod
    def get(self, blob: str, destination: Path) -> None:
        """Download a stored file."""

    @abstractmethod
    def list(self, prefix: str) -> list[str]:
        """Names of the stored files under a folder."""

    @abstractmethod
    def url(self, blob: str, minutes: int, download_name: str = "") -> str:
        """A read-only link to a stored file that stops working after some minutes (to play it in the app)."""

    @abstractmethod
    def digest(self, blob: str) -> str:
        """sha256 of what is actually stored, computed by reading the stored file back."""


class AzureCloudStore(CloudStore):
    name = "azure"

    def __init__(self, account_url: str, container: str, max_concurrency: int = 4) -> None:
        if not account_url:
            raise CloudError("acervo na nuvem não configurado (cloud.account_url)")
        self.account_url, self.container, self.max_concurrency = account_url, container, max_concurrency
        self._container_client = None

    def _client(self):  # noqa: ANN202 - azure ContainerClient
        if self._container_client is None:
            from azure.identity import AzureCliCredential
            from azure.storage.blob import BlobServiceClient

            # Entra ID login of this computer: the account has key access switched off
            service = BlobServiceClient(self.account_url, credential=AzureCliCredential(process_timeout=30))
            self._container_client = service.get_container_client(self.container)
        return self._container_client

    @staticmethod
    def _reason(exc: Exception) -> str:
        from azure.core.exceptions import ClientAuthenticationError, HttpResponseError, ServiceRequestError

        if isinstance(exc, ClientAuthenticationError):
            return "o login do Azure neste computador venceu ou não existe (rodar `az login`)"
        if isinstance(exc, HttpResponseError) and exc.status_code == 403:
            return "este login do Azure não tem permissão no acervo de vídeos"
        if isinstance(exc, ServiceRequestError):
            return "sem conexão com o Azure (verifique a internet)"
        return f"o Azure recusou a operação ({type(exc).__name__})"

    def head(self, blob: str) -> dict[str, Any] | None:
        from azure.core.exceptions import AzureError, ResourceNotFoundError

        try:
            props = self._client().get_blob_client(blob).get_blob_properties()
        except ResourceNotFoundError:
            return None
        except AzureError as exc:
            raise CloudError(self._reason(exc)) from exc
        return {"size": props.size, "sha256": (props.metadata or {}).get("sha256", "")}

    def put(self, path: Path, blob: str, sha256: str) -> None:
        from azure.core.exceptions import AzureError
        from azure.storage.blob import ContentSettings

        content_type = CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
        try:
            with path.open("rb") as handle:  # the SDK splits large files in blocks and sends them in parallel
                self._client().get_blob_client(blob).upload_blob(
                    handle, overwrite=True, max_concurrency=self.max_concurrency, metadata={"sha256": sha256},
                    content_settings=ContentSettings(content_type=content_type))
        except AzureError as exc:
            raise CloudError(self._reason(exc)) from exc

    def get(self, blob: str, destination: Path) -> None:
        from azure.core.exceptions import AzureError, ResourceNotFoundError

        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(destination.name + ".baixando")
        try:
            with partial.open("wb") as handle:
                self._client().get_blob_client(blob).download_blob(max_concurrency=self.max_concurrency).readinto(handle)
        except ResourceNotFoundError as exc:
            partial.unlink(missing_ok=True)
            raise CloudError(f"o arquivo {blob} não está no acervo") from exc
        except AzureError as exc:
            partial.unlink(missing_ok=True)
            raise CloudError(self._reason(exc)) from exc
        partial.replace(destination)

    def list(self, prefix: str) -> list[str]:
        from azure.core.exceptions import AzureError

        try:
            return sorted(b.name for b in self._client().list_blobs(name_starts_with=prefix))
        except AzureError as exc:
            raise CloudError(self._reason(exc)) from exc

    def url(self, blob: str, minutes: int, download_name: str = "") -> str:
        """Signed link good for `minutes`. With download_name the browser saves the file under that name
        instead of playing it."""
        from datetime import timedelta
        from urllib.parse import quote

        from azure.core.exceptions import AzureError
        from azure.storage.blob import BlobSasPermissions, generate_blob_sas

        try:
            container = self._client()
            service = container._get_blob_service_client()  # noqa: SLF001 - same credential, account-level call
            now = datetime.now(UTC)
            expiry = now + timedelta(minutes=minutes)
            # No account key exists: the link is signed with a key Azure issues to this login for a few hours
            delegation = service.get_user_delegation_key(now - timedelta(minutes=5), expiry)
            sas = generate_blob_sas(account_name=container.account_name, container_name=self.container, blob_name=blob,
                                    user_delegation_key=delegation, permission=BlobSasPermissions(read=True),
                                    start=now - timedelta(minutes=5), expiry=expiry,
                                    content_disposition=(f"attachment; filename*=UTF-8''{quote(download_name)}"
                                                         if download_name else None))
        except AzureError as exc:
            raise CloudError(self._reason(exc)) from exc
        register_secrets([sas])  # the signed link never reaches a log sink
        return f"{container.get_blob_client(blob).url}?{sas}"

    def digest(self, blob: str) -> str:
        from azure.core.exceptions import AzureError

        sha = hashlib.sha256()
        try:  # streamed: nothing is written to this computer
            for chunk in self._client().get_blob_client(blob).download_blob(max_concurrency=self.max_concurrency).chunks():
                sha.update(chunk)
        except AzureError as exc:
            raise CloudError(self._reason(exc)) from exc
        return sha.hexdigest()


class MockCloudStore(CloudStore):
    """Offline stand-in: a folder inside the cache plays the container (tests and KSF_USE_MOCKS runs)."""

    name = "mock"

    def __init__(self, root: Path) -> None:
        self.root = root

    def _file(self, blob: str) -> Path:
        return self.root / blob

    def head(self, blob: str) -> dict[str, Any] | None:
        path = self._file(blob)
        if not path.exists():
            return None
        return {"size": path.stat().st_size, "sha256": sha256_of(path)}

    def put(self, path: Path, blob: str, sha256: str) -> None:
        target = self._file(blob)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)

    def get(self, blob: str, destination: Path) -> None:
        source = self._file(blob)
        if not source.exists():
            raise CloudError(f"o arquivo {blob} não está no acervo")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)

    def list(self, prefix: str) -> list[str]:
        if not self.root.exists():
            return []
        names = (p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())
        return sorted(n for n in names if n.startswith(prefix))

    def url(self, blob: str, minutes: int, download_name: str = "") -> str:
        if not self._file(blob).exists():
            raise CloudError(f"o arquivo {blob} não está no acervo")
        return str(self._file(blob))

    def digest(self, blob: str) -> str:
        if not self._file(blob).exists():
            raise CloudError(f"o arquivo {blob} não está no acervo")
        return sha256_of(self._file(blob))


def build_cloud_store(settings: Settings) -> CloudStore | None:
    """The archive configured in cloud.provider, or None when it is switched off."""
    cfg = settings.cloud
    if cfg.provider == "none":
        return None
    if cfg.provider == "mock":
        return MockCloudStore(settings.path(settings.paths.cache) / "mock_cloud")
    return AzureCloudStore(cfg.account_url, cfg.container, cfg.max_concurrency)


# -------------------------------------------------------------------------------------------- what goes up
@dataclass(frozen=True)
class Item:
    blob: str  # name in the container, e.g. documentarios/DOC001/final_video.mp4
    path: Path  # where the file lives on this computer


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def story_prefix(settings: Settings, story_id: str) -> str:
    """historias/<ID>/ or documentarios/<ID>/, by the content type recorded in the manifest."""
    manifest = settings.path(settings.paths.manifests) / f"{story_id}.json"
    kind = ""
    if manifest.exists():
        try:
            kind = str(read_json(manifest).get("content_type", ""))
        except (OSError, ValueError):
            kind = ""
    return f"{'documentarios' if kind.upper() == 'DOCUMENTARY' else 'historias'}/{story_id}/"


def story_items(settings: Settings, story_id: str) -> list[Item]:
    prefix = story_prefix(settings, story_id)
    folder = settings.path(settings.paths.output) / "stories" / story_id
    items = [Item(prefix + name, folder / relative) for relative, name in STORY_FILES]
    items.append(Item(prefix + "manifest.json", settings.path(settings.paths.manifests) / f"{story_id}.json"))
    return items


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def read_index(settings: Settings) -> dict[str, dict[str, Any]]:
    """{blob: {size, mtime, sha256, uploaded_at}} of what this computer knows to be in the cloud."""
    path = settings.path(settings.cloud.index)
    if not path.exists():
        return {}
    try:
        return dict(read_json(path))
    except (OSError, ValueError):
        return {}


def story_ids(settings: Settings) -> list[str]:
    """Stories with a finished video, on this computer or already moved to the cloud."""
    root = settings.path(settings.paths.output) / "stories"
    if not root.exists():
        return []
    index = read_index(settings)
    return sorted(p.name for p in root.iterdir() if p.is_dir() and (
        (p / "video" / "final_video.mp4").exists() or story_prefix(settings, p.name) + "final_video.mp4" in index))


def standalone_prefix(record: Any) -> str:  # record: standalone.StandaloneVideo
    return f"{'aulas' if record.kind == 'aula' else 'avulsos'}/{record.id}/"


def standalone_items(store: Any, record: Any) -> list[Item]:  # store: standalone.StandaloneStore
    prefix, folder = standalone_prefix(record), store.folder(record.id)
    video = store.video_path(record)
    items = [Item(prefix + f"video{video.suffix.lower() or '.mp4'}", video), Item(prefix + "record.json", folder / "record.json")]
    for name in (record.reels_file, record.thumbnail_file, record.captions_file):
        if name:
            items.append(Item(prefix + Path(name).name, folder / name))
    return items


def download_prefix(record: Any) -> str:  # record: downloads.DownloadRecord
    return f"downloads/{record.id}/"


def download_items(store: Any, record: Any) -> list[Item]:  # store: downloads.DownloadStore
    prefix, folder = download_prefix(record), store.folder(record.id)
    items = [Item(prefix + record.media_file, folder / record.media_file), Item(prefix + "record.json", folder / "record.json")]
    if record.thumbnail_file:
        items.append(Item(prefix + record.thumbnail_file, folder / record.thumbnail_file))
    return items


def extra_items(settings: Settings) -> list[Item]:
    """Finished files rendered outside the app (cloud.extra): <prefix>/<path below root>."""
    items = []
    for extra in settings.cloud.extra:
        root = settings.path(extra.root)
        if not root.exists():
            continue
        for path in sorted(root.glob(extra.pattern)):
            if path.is_file():
                items.append(Item(f"{extra.prefix.strip('/')}/{path.relative_to(root).as_posix()}", path))
    return items


# ----------------------------------------------------------------------------------------------- archive
@dataclass
class SyncReport:
    uploaded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # expected file that is neither here nor in the cloud
    failed: dict[str, str] = field(default_factory=dict)
    uploaded_bytes: int = 0
    removed: list[str] = field(default_factory=list)  # local video files deleted after the cloud copy was checked
    removed_bytes: int = 0

    @property
    def ok(self) -> bool:
        return not self.failed

    def merge(self, other: SyncReport) -> SyncReport:
        self.uploaded += other.uploaded
        self.skipped += other.skipped
        self.missing += other.missing
        self.failed.update(other.failed)
        self.uploaded_bytes += other.uploaded_bytes
        self.removed += other.removed
        self.removed_bytes += other.removed_bytes
        return self

    def summary(self) -> str:
        megabytes = f"{self.uploaded_bytes / 1024 / 1024:,.0f}".replace(",", ".")
        parts = [f"{len(self.uploaded)} enviado(s) ({megabytes} MB)", f"{len(self.skipped)} já estava(m) na nuvem"]
        if self.removed:
            freed = f"{self.removed_bytes / 1024 / 1024:,.0f}".replace(",", ".")
            parts.append(f"{len(self.removed)} vídeo(s) tirado(s) deste computador ({freed} MB)")
        if self.failed:
            parts.append(f"{len(self.failed)} com erro")
        return ", ".join(parts)


class Archive:
    """Sends finished videos to the cloud store and remembers what is there."""

    def __init__(self, settings: Settings, store: CloudStore | None = None) -> None:
        self.settings = settings
        self.store = store if store is not None else build_cloud_store(settings)
        self.index_path = settings.path(settings.cloud.index)

    @property
    def enabled(self) -> bool:
        return self.store is not None

    # --- local index: {blob: {size, mtime, sha256, uploaded_at}}
    def index(self) -> dict[str, dict[str, Any]]:
        return read_index(self.settings)

    def _remember(self, index: dict[str, dict[str, Any]], item: Item, digest: str) -> None:
        stat = item.path.stat()
        index[item.blob] = {"size": stat.st_size, "mtime": int(stat.st_mtime), "sha256": digest,
                            "uploaded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
        atomic_write_json(self.index_path, index)

    def sync(self, items: list[Item]) -> SyncReport:
        report = SyncReport()
        if self.store is None:
            return report
        index = self.index()
        for item in items:
            if not item.path.exists():
                # a video that already lives only in the cloud is exactly where it should be
                (report.skipped if item.blob in index else report.missing).append(item.blob)
                continue
            stat = item.path.stat()
            known = index.get(item.blob)
            if known and known.get("size") == stat.st_size and known.get("mtime") == int(stat.st_mtime):
                report.skipped.append(item.blob)
                continue
            try:
                digest = sha256_of(item.path)
                remote = self.store.head(item.blob)
                if remote and remote.get("size") == stat.st_size and remote.get("sha256") == digest:
                    report.skipped.append(item.blob)  # already there (uploaded from another run or computer)
                else:
                    logger.info("cloud: sending %s (%.0f MB)", item.blob, stat.st_size / 1024 / 1024)
                    self.store.put(item.path, item.blob, digest)
                    report.uploaded.append(item.blob)
                    report.uploaded_bytes += stat.st_size
                self._remember(index, item, digest)
            except (CloudError, OSError) as exc:
                report.failed[item.blob] = str(exc)
                logger.warning("cloud: %s not sent: %s", item.blob, exc)
                if isinstance(exc, CloudError) and "login" in str(exc):
                    break  # every other file would fail the same way
        if report.ok and not self.settings.cloud.keep_local_videos:
            self.release(items, report)
        return report

    def release(self, items: list[Item], report: SyncReport | None = None) -> SyncReport:
        """Delete the local copy of every video that is in the cloud and identical there. Identical is not assumed
        from the upload having succeeded: the stored file is read back from the cloud and its sha256 compared with
        the local file's. Anything that cannot be confirmed stays on this computer."""
        report = report if report is not None else SyncReport()
        if self.store is None:
            return report
        index = self.index()
        for item in items:
            if not is_video(item.path) or not item.path.exists():
                continue
            stat = item.path.stat()
            known = index.get(item.blob) or {}
            try:
                digest = (known["sha256"] if known.get("size") == stat.st_size and known.get("mtime") == int(stat.st_mtime)
                          and known.get("sha256") else sha256_of(item.path))
                remote = self.store.head(item.blob)
                stored = self.store.digest(item.blob) if remote and remote.get("size") == stat.st_size else ""
            except (CloudError, OSError) as exc:
                logger.warning("cloud: %s kept on this computer (could not confirm the cloud copy): %s", item.blob, exc)
                continue
            if stored != digest:
                logger.warning("cloud: %s kept on this computer (the cloud copy is not identical)", item.blob)
                continue
            try:
                item.path.unlink()
            except OSError as exc:  # e.g. open in a player: the next task removes it
                logger.warning("cloud: %s could not be removed from this computer: %s", item.path, exc)
                continue
            report.removed.append(item.blob)
            report.removed_bytes += stat.st_size
        return report

    def clear_derived(self) -> SyncReport:
        """Videos that are only copies or caches: the per-story copy in output/videos (when the story's video is in
        the cloud with the same content) and the render caches. Nothing here is the only copy of anything."""
        report = SyncReport()
        if self.store is None or self.settings.cloud.keep_local_videos:
            return report
        index = self.index()
        copies = self.settings.path(self.settings.paths.output) / "videos"
        for path in sorted(copies.glob("*.mp4")) if copies.exists() else []:
            entry = index.get(story_prefix(self.settings, path.stem) + "final_video.mp4")
            if entry and entry.get("size") == path.stat().st_size and entry.get("sha256") == sha256_of(path):
                self._drop(path, report)
        for cache in self.settings.cloud.video_caches:
            folder = self.settings.path(cache)
            for path in sorted(p for p in folder.rglob("*") if p.is_file() and is_video(p)) if folder.exists() else []:
                self._drop(path, report)
        return report

    @staticmethod
    def _drop(path: Path, report: SyncReport) -> None:
        try:
            size = path.stat().st_size
            path.unlink()
        except OSError:
            return
        report.removed.append(path.name)
        report.removed_bytes += size

    def sync_story(self, story_id: str) -> SyncReport:
        return self.sync(story_items(self.settings, story_id))

    def sync_standalone(self, video_id: str) -> SyncReport:
        from kids_story_factory.standalone import StandaloneStore

        store = StandaloneStore(self.settings)
        return self.sync(standalone_items(store, store.require(video_id)))

    def sync_download(self, record_id: str) -> SyncReport:
        from kids_story_factory.downloads import DownloadStore

        store = DownloadStore(self.settings)
        return self.sync(download_items(store, store.require(record_id)))

    def sync_all(self) -> SyncReport:
        from kids_story_factory.downloads import DownloadStore
        from kids_story_factory.standalone import StandaloneStore

        report = SyncReport()
        for story_id in story_ids(self.settings):
            report.merge(self.sync_story(story_id))
        store = StandaloneStore(self.settings)
        for record in store.list():
            report.merge(self.sync(standalone_items(store, record)))
        downloads = DownloadStore(self.settings)
        for saved in downloads.list():
            report.merge(self.sync(download_items(downloads, saved)))
        report.merge(self.sync(extra_items(self.settings)))
        return report

    def local_videos(self) -> list[Path]:
        """Video files of the app that are on this computer right now (empty when everything lives in the cloud)."""
        from kids_story_factory.downloads import DownloadStore
        from kids_story_factory.standalone import StandaloneStore

        store, downloads = StandaloneStore(self.settings), DownloadStore(self.settings)
        items = [i for story_id in story_ids(self.settings) for i in story_items(self.settings, story_id)]
        items += [i for record in store.list() for i in standalone_items(store, record)]
        items += [i for saved in downloads.list() for i in download_items(downloads, saved)]
        items += extra_items(self.settings)
        found = {i.path for i in items if is_video(i.path) and i.path.exists()}
        copies = self.settings.path(self.settings.paths.output) / "videos"
        found |= set(copies.glob("*.mp4")) if copies.exists() else set()
        for cache in self.settings.cloud.video_caches:
            folder = self.settings.path(cache)
            found |= {p for p in folder.rglob("*") if p.is_file() and is_video(p)} if folder.exists() else set()
        return sorted(found)

    def playback_url(self, blob: str, download_name: str = "") -> str:
        """Link that plays the file; with download_name, one that saves it under that name."""
        if self.store is None:
            raise CloudError("o acervo na nuvem está desligado (cloud.provider)")
        return self.store.url(blob, self.settings.cloud.playback_minutes, download_name)

    # --- restore: bring back files that are missing on this computer
    def restore(self, items: list[Item]) -> list[str]:
        if self.store is None:
            raise CloudError("o acervo na nuvem está desligado (cloud.provider)")
        restored = []
        for item in items:
            if item.path.exists():
                continue
            if self.store.head(item.blob) is None:
                continue
            self.store.get(item.blob, item.path)
            restored.append(item.blob)
        return restored

    def restore_story(self, story_id: str) -> list[str]:
        return self.restore(story_items(self.settings, story_id))

    def restore_extra(self, folder: str) -> list[str]:
        """Files rendered outside the app (cloud.extra) below a cloud folder, e.g. clipes/meu-clipe. They left the disk, so the index says which exist."""
        if self.store is None:
            raise CloudError("o acervo na nuvem está desligado (cloud.provider)")
        wanted = folder.strip("/") + "/"
        items = []
        for blob in self.index():
            if blob.startswith(wanted):
                for extra in self.settings.cloud.extra:
                    head = extra.prefix.strip("/") + "/"
                    if blob.startswith(head):
                        items.append(Item(blob, self.settings.path(extra.root) / blob[len(head):]))
                        break
        if not items:
            raise CloudError(f"nada no acervo em {folder}")
        return self.restore(items)

    def restore_standalone(self, video_id: str) -> list[str]:
        from kids_story_factory.standalone import StandaloneStore, StandaloneVideo

        if self.store is None:
            raise CloudError("o acervo na nuvem está desligado (cloud.provider)")
        store = StandaloneStore(self.settings)
        record = store.load(video_id)
        restored = []
        if record is None:  # the whole folder is gone: the record comes first, it says which files exist
            for prefix in (f"avulsos/{video_id}/", f"aulas/{video_id}/"):
                if self.store.head(prefix + "record.json") is not None:
                    self.store.get(prefix + "record.json", store.folder(video_id) / "record.json")
                    restored.append(prefix + "record.json")
                    break
            record = store.load(video_id)
            if record is None:
                raise CloudError(f"o vídeo {video_id} não está no acervo")
            record = StandaloneVideo.model_validate(record.model_dump())
        return restored + self.restore(standalone_items(store, record))

    def restore_download(self, record_id: str) -> list[str]:
        from kids_story_factory.downloads import DownloadStore

        if self.store is None:
            raise CloudError("o acervo na nuvem está desligado (cloud.provider)")
        store = DownloadStore(self.settings)
        restored = []
        if store.load(record_id) is None:  # the whole folder is gone: the record comes first, it says which files exist
            blob = f"downloads/{record_id}/record.json"
            if self.store.head(blob) is None:
                raise CloudError(f"o download {record_id} não está no acervo")
            self.store.get(blob, store.folder(record_id) / "record.json")
            restored.append(blob)
        return restored + self.restore(download_items(store, store.require(record_id)))


# ------------------------------------------------------------------------------------- status for the app
@dataclass(frozen=True)
class CloudStatus:
    saved: bool  # the video itself is in the cloud and unchanged since
    files: int
    uploaded_at: str  # latest upload of this group, ISO (empty when nothing went up)
    video_blob: str = ""  # name of the main video in the cloud ("" when it is not there)
    local: bool = False  # the video file is on this computer right now

    @property
    def label(self) -> str:
        if not self.saved:
            return "☁️ Ainda não está na nuvem"
        when = self.uploaded_at[:10]
        day = f"{when[8:10]}/{when[5:7]}/{when[:4]}" if len(when) == 10 else ""
        return f"☁️ Guardado na nuvem ({self.files} arquivo(s){', ' + day if day else ''})"


def status_of(settings: Settings, items: list[Item]) -> CloudStatus:
    """What the local index says about these files (no call to Azure)."""
    index = read_index(settings)
    known = [(item, index[item.blob]) for item in items if item.blob in index]
    # the first video item is the main one; a group with no video (a saved MP3) has its first file as the main one
    main = next((item for item in items if is_video(item.path)), items[0] if items else None)
    entry = index.get(main.blob) if main else None
    local = bool(main and main.path.exists())
    # in the cloud and, when a local file is still around, the same one that went up
    saved = bool(entry and (not local or entry.get("size") == main.path.stat().st_size))
    latest = max((e.get("uploaded_at", "") for _, e in known), default="")
    return CloudStatus(saved=saved, files=len(known), uploaded_at=latest,
                       video_blob=main.blob if main and entry else "", local=local)


def in_cloud(settings: Settings, items: list[Item], path: Path) -> bool:
    """Is this file one of the items and already in the cloud? (lets a check accept a video that left this computer)"""
    index = read_index(settings)
    return any(item.blob in index for item in items if item.path == path)


def check(settings: Settings) -> tuple[bool, str]:
    """Is the archive reachable with this computer's login? (one cheap listing call)"""
    store = build_cloud_store(settings)
    if store is None:
        return False, "O acervo na nuvem está desligado."
    try:
        count = len(store.list(""))
    except CloudError as exc:
        return False, f"Não deu para acessar o acervo: {exc}."
    return True, f"Conectado; {count} arquivo(s) guardado(s)."
