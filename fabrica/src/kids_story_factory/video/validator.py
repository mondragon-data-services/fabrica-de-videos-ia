"""Final video validation (section 23 / MVP criteria 8–11): codecs, 1920x1080 16:9, fps, duration, faststart,
audio present and a full decode pass proving the file plays end to end."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from kids_story_factory.video.ffmpeg import FFmpegError, FFmpegTools, probe, run_ffmpeg


@dataclass
class VideoValidation:
    ok: bool = False
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    audio_codec: str = ""
    pixel_format: str = ""
    audio_sample_rate: int = 0
    size_bytes: int = 0
    faststart: bool = False
    fully_decodable: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return dict(self.__dict__)


def moov_before_mdat(path: Path) -> bool:
    """True when the MP4 'moov' atom precedes 'mdat' (progressive playback / faststart)."""
    with path.open("rb") as handle:
        offset = 0
        size_total = path.stat().st_size
        while offset < size_total:
            handle.seek(offset)
            header = handle.read(8)
            if len(header) < 8:
                return False
            size, kind = struct.unpack(">I4s", header)
            if size == 1:
                size = struct.unpack(">Q", handle.read(8))[0]
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if size < 8:
                return False
            offset += size
    return False


def validate_video(tools: FFmpegTools, path: Path, *, width: int, height: int, fps: int, expected_duration: float | None,
                   duration_tolerance: float = 0.5, video_codec: str = "h264", audio_codec: str = "aac",
                   full_decode: bool = True, timeout: float = 3600) -> VideoValidation:
    result = VideoValidation()
    if not path.exists() or path.stat().st_size == 0:
        result.errors.append("video file missing or empty")
        return result
    result.size_bytes = path.stat().st_size
    try:
        info = probe(tools, path)
    except FFmpegError as exc:
        result.errors.append(f"ffprobe failed: {exc}")
        return result
    video, audio = info.video, info.audio
    result.duration = info.duration
    if video is None:
        result.errors.append("no video stream")
    else:
        result.width, result.height = int(video.get("width", 0)), int(video.get("height", 0))
        result.video_codec = str(video.get("codec_name", ""))
        result.pixel_format = str(video.get("pix_fmt", ""))
        result.fps = round(info.fps or 0.0, 3)
        if result.video_codec != video_codec:
            result.errors.append(f"video codec {result.video_codec} != {video_codec}")
        if (result.width, result.height) != (width, height):
            result.errors.append(f"resolution {result.width}x{result.height} != {width}x{height}")
        if result.height and abs(result.width / result.height - 16 / 9) > 0.01:
            result.errors.append("aspect ratio is not 16:9")
        if abs(result.fps - fps) > 0.01:
            result.errors.append(f"frame rate {result.fps} != {fps}")
        if result.pixel_format != "yuv420p":
            result.warnings.append(f"pixel format {result.pixel_format} (yuv420p recommended)")
    if audio is None:
        result.errors.append("no audio stream")
    else:
        result.audio_codec = str(audio.get("codec_name", ""))
        result.audio_sample_rate = int(audio.get("sample_rate", 0) or 0)
        if result.audio_codec != audio_codec:
            result.errors.append(f"audio codec {result.audio_codec} != {audio_codec}")
    if expected_duration is not None and abs(result.duration - expected_duration) > duration_tolerance:
        result.errors.append(f"duration {result.duration:.2f}s != expected {expected_duration:.2f}s")
    result.faststart = moov_before_mdat(path)
    if not result.faststart:
        result.warnings.append("moov atom is not at the start (faststart missing)")
    if full_decode and not result.errors:
        try:
            completed = run_ffmpeg([tools.ffmpeg, "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
                                   timeout=timeout, description="full decode check")
            result.fully_decodable = not completed.stderr.strip()
            if not result.fully_decodable:
                result.errors.append(f"decode errors: {completed.stderr.strip()[:300]}")
        except FFmpegError as exc:
            result.errors.append(f"file cannot be decoded end to end: {exc}")
    result.ok = not result.errors
    return result
