"""YouTube downloads ("Baixar do YouTube"): save a video, or only its sound, from a YouTube link to use later.

The library is yt-dlp, the community standard (pytube and youtube-dl no longer keep up with YouTube's changes; yt-dlp
is updated within days of each one). Above 360p YouTube serves picture and sound as separate streams, so the factory's
ffmpeg joins them. A JavaScript runtime (Node, already on this computer, or Deno) lets yt-dlp solve YouTube's speed
challenge; without one the high qualities download slowly or are missing.

Each download lives in data/downloads/<YT001>/ (record.json, the media file and a small cover). Like every video of
the app it is kept in the cloud archive (cloud.py, folder downloads/): once the task ends the file is sent, checked
and removed from this computer.

Only YouTube links are accepted, and only one video at a time (a link to a playlist or a channel is refused).
Whoever downloads is responsible for having the right to use the video; the app says so and shows the licence.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, Field

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.utils import atomic_write_json, read_json, sha256_file, utc_now_iso

logger = get_logger(__name__)
STAGE = "download_youtube"
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
# above this YouTube only has VP9/AV1 (no H.264): fine in browsers and VLC, not in every editor
H264_MAX_HEIGHT = 1080
COVER_SIZE = (640, 360)
HEIGHT_NAMES = {144: "144p", 240: "240p", 360: "360p", 480: "480p", 720: "720p (HD)", 1080: "1080p (Full HD)",
                1440: "1440p (2K)", 2160: "2160p (4K)", 4320: "4320p (8K)"}
CODEC_RANK = {"avc1": 0, "av01": 1, "vp09": 2}  # the codec whose size is quoted for a quality: the one the download picks


class DownloadError(RuntimeError):
    """Plain-language reason a video could not be looked up or saved (shown to the operator)."""


# ------------------------------------------------------------------------------------------------ links


def parse_url(raw: str) -> tuple[str, str]:
    """(canonical link, video id) of a YouTube link. Anything that is not one video on YouTube is refused, so the
    downloader is never pointed at another site, a playlist or a channel."""
    text = raw.strip()
    if "://" not in text:
        text = "https://" + text  # pasted without the https://
    try:
        parsed = urlparse(text)
        host = (parsed.hostname or "").lower()
    except ValueError:
        host = ""
        parsed = urlparse("")
    if parsed.scheme not in ("http", "https") or host not in YOUTUBE_HOSTS:
        raise DownloadError("Esse link não é do YouTube. Cole o endereço de um vídeo, "
                            "como https://www.youtube.com/watch?v=…")
    if host.endswith("youtu.be"):
        candidate = parsed.path.strip("/").split("/")[0]
    elif parsed.path == "/watch":
        candidate = (parse_qs(parsed.query).get("v") or [""])[0]
    else:
        match = re.fullmatch(r"/(?:shorts|live|embed|v)/([A-Za-z0-9_-]{11})/?", parsed.path)
        candidate = match.group(1) if match else ""
    if not VIDEO_ID.fullmatch(candidate):
        raise DownloadError("Não achei um vídeo nesse link. Abra o vídeo no YouTube e copie o endereço da barra do "
                            "navegador (links de lista ou de canal não funcionam).")
    return f"https://www.youtube.com/watch?v={candidate}", candidate


# ------------------------------------------------------------------------------------------------ what a video offers


def quality_name(width: int, height: int) -> str:
    """'1080p (Full HD)' for a picture of that size. Named by the shorter side, so a vertical Short of 1080x1920 is
    1080p and not '1920p'."""
    side = min(width, height) if width and height else height
    return HEIGHT_NAMES.get(side, f"{side}p")


@dataclass(frozen=True)
class QualityOption:
    height: int  # the picture's real height: what yt-dlp is asked for (1920 for a vertical Short)
    width: int
    fps: int
    size_bytes: int  # estimate of the file (picture + sound); 0 when YouTube does not say

    @property
    def short_side(self) -> int:
        return min(self.width, self.height) if self.width else self.height

    @property
    def label(self) -> str:
        return quality_name(self.width, self.height)


@dataclass(frozen=True)
class VideoInfo:
    video_id: str
    url: str
    title: str
    channel: str
    duration: float
    thumbnail: str
    license: str
    options: list[QualityOption]  # best first
    audio_size_bytes: int  # estimate of the MP3's source stream


def _size(entry: dict[str, Any], duration: float = 0.0) -> int:
    """Bytes YouTube says the stream has; for the high qualities it only gives the bit rate, so length x rate."""
    stated = int(entry.get("filesize") or entry.get("filesize_approx") or 0)
    if stated or not duration:
        return stated
    return int(float(entry.get("tbr") or 0) * 1000 / 8 * duration)


def video_info(raw: dict[str, Any], link: str) -> VideoInfo:
    """What the app shows before downloading, from yt-dlp's description of the video."""
    formats = raw.get("formats") or []
    duration = float(raw.get("duration") or 0)

    def size_of(entry: dict[str, Any]) -> int:
        return _size(entry, duration)

    audio_only = [f for f in formats if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")]
    # the sound the download picks: AAC (m4a) when there is one
    sound = max((f for f in audio_only if f.get("ext") == "m4a"), key=size_of, default=None) \
        or max(audio_only, key=size_of, default=None)
    audio_size = size_of(sound) if sound else 0
    by_height: dict[int, list[dict[str, Any]]] = {}
    for f in formats:
        height = int(f.get("height") or 0)
        # the HLS variants (m3u8, "enhanced bitrate") are never what the download picks: they would inflate the estimate
        if height and f.get("vcodec") not in (None, "none") and not str(f.get("protocol") or "").startswith("m3u8"):
            by_height.setdefault(height, []).append(f)
    options = []
    for height, group in by_height.items():
        quoted = min(group, key=lambda f: CODEC_RANK.get(str(f.get("vcodec") or "")[:4], 9))
        size = size_of(quoted)
        options.append(QualityOption(height=height, width=int(quoted.get("width") or 0),
                                     fps=int(max(float(f.get("fps") or 0) for f in group)),
                                     size_bytes=size + audio_size if size else 0))
    return VideoInfo(video_id=str(raw.get("id") or ""), url=link, title=str(raw.get("title") or "").strip(),
                     channel=str(raw.get("uploader") or raw.get("channel") or "").strip(),
                     duration=duration, thumbnail=str(raw.get("thumbnail") or ""),
                     license=str(raw.get("license") or "").strip(),
                     options=sorted(options, key=lambda o: o.height, reverse=True), audio_size_bytes=audio_size)


def format_selector(height: int) -> str:
    """yt-dlp format for the quality asked. The exact height comes first: where H.264 exists (up to 1080p) it is
    preferred, and above that VP9/AV1 is taken rather than silently dropping to a lower, H.264-only quality."""
    exact = f"bestvideo[height={height}]"
    upto = f"bestvideo[height<={height}]"
    return (f"{exact}[vcodec^=avc1]+bestaudio[ext=m4a]/{exact}+bestaudio[ext=m4a]/{exact}+bestaudio/"
            f"{upto}+bestaudio[ext=m4a]/{upto}+bestaudio/best[height<={height}]")


AUDIO_SELECTOR = "bestaudio[ext=m4a]/bestaudio/best"


def explain(message: str) -> str:
    """yt-dlp's English error, as a sentence that tells the operator what to do."""
    low = message.lower()
    rules = (
        (("private video",), "Esse vídeo é privado: só o dono consegue ver."),
        (("members-only", "join this channel"), "Esse vídeo é só para membros do canal; não dá para baixar."),
        (("confirm your age", "age-restricted", "age restricted"),
         "Esse vídeo tem restrição de idade; não dá para baixar sem entrar numa conta."),
        (("not a bot", "sign in to confirm"),
         "O YouTube pediu para confirmar que não somos um robô. Tente de novo daqui a pouco; se continuar, fale com quem cuida da instalação."),
        (("copyright",), "Esse vídeo foi bloqueado por direitos autorais."),
        (("not available in your country", "geo restrict", "blocked it in your country"),
         "Esse vídeo não pode ser visto neste país."),
        (("video unavailable", "this video is unavailable", "has been removed", "no longer available"),
         "Esse vídeo não está disponível (foi apagado, é privado ou o YouTube o tirou do ar)."),
        (("live event will begin", "premieres in"), "Esse vídeo ainda não começou (é uma estreia ou transmissão marcada)."),
        (("requested format is not available",),
         "Essa qualidade não existe para este vídeo. Veja as opções de novo e escolha outra."),
        (("http error 429", "too many requests"),
         "O YouTube limitou os downloads por agora. Espere alguns minutos e tente de novo."),
        (("getaddrinfo failed", "timed out", "connection reset", "network is unreachable", "remote end closed",
          "temporary failure in name resolution", "unable to download webpage"),
         "Não consegui falar com o YouTube. Confira a internet e tente de novo."),
        (("no space left on device", "disk full"), "Não há espaço no disco para guardar o vídeo. Fale com quem cuida da instalação."),
    )
    for needles, text in rules:
        if any(n in low for n in needles):
            return text
    short = re.sub(r"^(?:ERROR:\s*)?(?:\[[^\]]+\]\s*)*", "", message.strip().splitlines()[0] if message.strip() else "")
    return ("Não deu para baixar este vídeo. Se acontecer com outros vídeos também, quem cuida da instalação precisa atualizar o "
            f"programa de download (yt-dlp). Detalhe técnico: {short[:160]}")


# ------------------------------------------------------------------------------------------------ yt-dlp


class _Quiet:
    """yt-dlp logger: nothing goes to the screen; problems come back as exceptions."""

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        logger.debug("yt-dlp: %s", msg)

    def error(self, msg: str) -> None:
        logger.debug("yt-dlp: %s", msg)


def _options(settings: Settings, **extra: Any) -> dict[str, Any]:
    from kids_story_factory.video.ffmpeg import FFmpegNotFound, resolve_tools

    try:
        tools = resolve_tools(settings.ffmpeg_path, settings.ffprobe_path)
    except FFmpegNotFound as exc:
        raise DownloadError("O programa de montagem de vídeo (FFmpeg) não foi encontrado neste computador. "
                            "Fale com quem cuida da instalação.") from exc
    return {"quiet": True, "logger": _Quiet(), "noplaylist": True, "ffmpeg_location": tools.ffmpeg,
            "js_runtimes": {"deno": {}, "node": {}},  # whichever is installed
            "retries": 5, "fragment_retries": 5, "extractor_retries": 3, "socket_timeout": 30,
            "concurrent_fragment_downloads": 4, "overwrites": True, **extra}


def _check_allowed(settings: Settings, raw: dict[str, Any]) -> None:
    if raw.get("is_live") or raw.get("live_status") in ("is_live", "is_upcoming"):
        raise DownloadError("Esse vídeo é uma transmissão ao vivo (ou ainda vai começar). Espere ela terminar para baixar.")
    minutes = float(raw.get("duration") or 0) / 60
    if minutes > settings.downloads.max_minutes:
        raise DownloadError(f"Esse vídeo tem {minutes / 60:.1f} horas e passa do limite de "
                            f"{settings.downloads.max_minutes / 60:.0f} horas para baixar.")


def fetch_info(settings: Settings, url: str) -> VideoInfo:
    """Look the video up (nothing is downloaded): title, channel, length and the qualities it comes in."""
    import yt_dlp

    link, _ = parse_url(url)
    try:
        with yt_dlp.YoutubeDL(_options(settings, skip_download=True)) as ydl:
            raw = ydl.extract_info(link, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(explain(str(exc))) from exc
    _check_allowed(settings, raw)
    info = video_info(raw, link)
    if not info.options:
        raise DownloadError("O YouTube não ofereceu nenhuma qualidade de imagem para este vídeo.")
    return info


class Progress:
    """Share of the whole download, over every file yt-dlp fetches (picture, then sound). The total is known in
    advance when the formats say their size, so the percentage does not restart at the sound."""

    def __init__(self, report: Callable[[float], None], expected_bytes: int = 0) -> None:
        self.report, self.expected, self.files = report, expected_bytes, {}
        self.best = 0.0

    def hook(self, d: dict[str, Any]) -> None:
        if d.get("status") not in ("downloading", "finished"):
            return
        total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
        done = total if d["status"] == "finished" and total else int(d.get("downloaded_bytes") or 0)
        self.files[d.get("filename") or ""] = (done, total or done)
        whole = max(self.expected, sum(t for _, t in self.files.values()))
        if whole:
            self.best = max(self.best, min(sum(v for v, _ in self.files.values()) / whole, 1.0))
            self.report(self.best)


def _fetch_media(settings: Settings, link: str, *, height: int | None, folder: Path,
                 report: Callable[[float], None]) -> dict[str, Any]:
    """Download into folder as video.mp4 (height given) or audio.mp3 (height None). Returns yt-dlp's description."""
    import yt_dlp

    folder.mkdir(parents=True, exist_ok=True)
    progress = Progress(report)
    if height is None:
        extra: dict[str, Any] = {"format": AUDIO_SELECTOR, "outtmpl": str(folder / "audio.%(ext)s"),
                                 "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                                     "preferredquality": "192"}]}
    else:
        extra = {"format": format_selector(height), "merge_output_format": "mp4",
                 "outtmpl": str(folder / "video.%(ext)s")}
    try:
        with yt_dlp.YoutubeDL(_options(settings, progress_hooks=[progress.hook], **extra)) as ydl:
            info = ydl.extract_info(link, download=False)
            _check_allowed(settings, info)
            progress.expected = sum(_size(f, float(info.get("duration") or 0)) for f in info.get("requested_formats") or [info])
            ydl.process_ie_result(info, download=True)
            return info
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(explain(str(exc))) from exc


# ------------------------------------------------------------------------------------------------ the library


class DownloadRecord(BaseModel):
    id: str  # YT001
    video_id: str  # YouTube's own id
    url: str
    title: str
    channel: str = ""
    license: str = ""
    kind: Literal["video", "audio"] = "video"
    quality: str = ""  # what the file is: "1080p" or "MP3"
    requested_height: int = 0  # what was asked for (0 = sound only): a repeated request is not downloaded again
    media_file: str  # file name inside the record folder
    thumbnail_file: str | None = None
    duration_seconds: float = 0.0
    width: int = 0
    height: int = 0
    size_bytes: int = 0
    file_hash: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    created_by: str = ""

    @property
    def save_name(self) -> str:
        """Name the file gets when it is saved from the browser: the title, not 'video.mp4'."""
        title = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", self.title)
        title = re.sub(r"\s+", " ", title).strip(" .")[:90] or self.video_id
        return f"{title} [{self.quality}]{Path(self.media_file).suffix}"


class DownloadStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.path(settings.downloads.root)

    def folder(self, record_id: str) -> Path:
        return self.root / record_id

    def media_path(self, record: DownloadRecord) -> Path:
        return self.folder(record.id) / record.media_file

    def thumbnail_path(self, record: DownloadRecord) -> Path | None:
        return self.folder(record.id) / record.thumbnail_file if record.thumbnail_file else None

    def save(self, record: DownloadRecord) -> DownloadRecord:
        atomic_write_json(self.folder(record.id) / "record.json", record.model_dump(mode="json"))
        return record

    def load(self, record_id: str) -> DownloadRecord | None:
        path = self.folder(record_id) / "record.json"
        if not path.exists():
            return None
        return DownloadRecord.model_validate(read_json(path))

    def require(self, record_id: str) -> DownloadRecord:
        record = self.load(record_id)
        if record is None:
            raise DownloadError(f"o download {record_id} não foi encontrado")
        return record

    def list(self) -> list[DownloadRecord]:
        if not self.root.exists():
            return []
        records = [self.load(p.name) for p in self.root.iterdir() if (p / "record.json").exists()]
        return sorted((r for r in records if r), key=lambda r: r.created_at, reverse=True)

    def next_id(self) -> str:
        numbers = [int(m.group(1)) for p in (self.root.iterdir() if self.root.exists() else [])
                   if (m := re.fullmatch(r"YT(\d{3,})", p.name))]
        return f"YT{max(numbers, default=0) + 1:03d}"

    def find(self, video_id: str, requested_height: int) -> DownloadRecord | None:
        return next((r for r in self.list() if r.video_id == video_id and r.requested_height == requested_height), None)


def _save_cover(url: str, folder: Path) -> str | None:
    """A small JPEG of the video's cover for the library. The video does not depend on it."""
    if not url:
        return None
    try:
        import io

        import requests
        from PIL import Image

        response = requests.get(url, timeout=20)
        response.raise_for_status()
        with Image.open(io.BytesIO(response.content)) as image:
            image = image.convert("RGB")
            image.thumbnail(COVER_SIZE)
            image.save(folder / "thumbnail.jpg", "JPEG", quality=85, optimize=True)
        return "thumbnail.jpg"
    except Exception as exc:  # noqa: BLE001 - a missing cover never fails the download
        logger.warning("cover not saved: %s", exc)
        return None


def download(settings: Settings, store: DownloadStore, url: str, *, height: int | None = None, by: str = "",
             report: Callable[[float], None] | None = None) -> tuple[DownloadRecord, bool]:
    """Save the video (height given) or only its sound (height None) and register it. Returns (record, new):
    a video already saved in that quality is not downloaded again."""
    from kids_story_factory.video.ffmpeg import FFmpegError, probe, resolve_tools

    link, video_id = parse_url(url)
    existing = store.find(video_id, height or 0)
    if existing is not None:
        log_event(logger, "already downloaded; skipping", story_id=existing.id, stage=STAGE)
        return existing, False
    record_id = store.next_id()
    folder = store.folder(record_id)
    last = [-1]

    def progress(fraction: float) -> None:  # one log line per 10%
        step = int(fraction * 10)
        if step > last[0]:
            last[0] = step
            log_event(logger, f"download {step * 10}%", story_id=record_id, stage=STAGE)

    try:
        info = _fetch_media(settings, link, height=height, folder=folder, report=report or progress)
        media = folder / ("audio.mp3" if height is None else "video.mp4")
        if not media.exists():
            raise DownloadError("O download terminou, mas o arquivo não apareceu. Tente de novo.")
        try:
            media_info = probe(resolve_tools(settings.ffmpeg_path, settings.ffprobe_path), media)
        except FFmpegError as exc:
            raise DownloadError("O arquivo baixado está com defeito. Tente de novo.") from exc
        if media_info.duration <= 0:
            raise DownloadError("O arquivo baixado está vazio. Tente de novo.")
        stream = media_info.video or {}
        width, actual = int(stream.get("width") or 0), int(stream.get("height") or 0)
        for leftover in folder.iterdir():  # yt-dlp's loose parts (f137.mp4, .part...) must not stay
            if leftover == media:
                continue
            if leftover.is_file():
                leftover.unlink(missing_ok=True)
            else:
                shutil.rmtree(leftover, ignore_errors=True)
        record = DownloadRecord(
            id=record_id, video_id=video_id, url=link, title=str(info.get("title") or video_id).strip(),
            channel=str(info.get("uploader") or info.get("channel") or "").strip(), license=str(info.get("license") or "").strip(),
            kind="audio" if height is None else "video",
            quality="MP3" if height is None else quality_name(width, actual or height), requested_height=height or 0,
            media_file=media.name, duration_seconds=round(media_info.duration, 2),
            width=width, height=actual, size_bytes=media.stat().st_size,
            file_hash=sha256_file(media), created_by=by)
        record.thumbnail_file = _save_cover(str(info.get("thumbnail") or ""), folder)
        store.save(record)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # nothing half-saved stays in the library
        raise
    log_event(logger, f"saved {record.quality} ({record.size_bytes // (1024 * 1024)} MB)", story_id=record.id, stage=STAGE)
    return record, True
