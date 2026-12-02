"""Audio validation (section 16) via FFprobe + volumedetect."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from kids_story_factory.video.ffmpeg import FFmpegError, FFmpegTools, probe, volume_stats


@dataclass
class AudioValidation:
    ok: bool = False
    duration: float = 0.0
    sample_rate: int = 0
    channels: int = 0
    codec: str = ""
    size_bytes: int = 0
    max_volume_db: float | None = None
    mean_volume_db: float | None = None
    clipped_ratio: float = 0.0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {k: v for k, v in self.__dict__.items()}


def validate_audio(tools: FFmpegTools, path: Path, *, expected_sample_rate: int | None = None,
                   expected_codec: str | None = None, expected_duration: float | None = None,
                   duration_tolerance_ratio: float = 0.6, clipping_threshold_db: float = -0.05,
                   max_clipped_sample_ratio: float = 0.001, check_levels: bool = True,
                   duration_is_error: bool = True) -> AudioValidation:
    result = AudioValidation()
    if not path.exists():
        result.errors.append("file does not exist")
        return result
    result.size_bytes = path.stat().st_size
    if result.size_bytes == 0:
        result.errors.append("file is empty")
        return result
    try:
        info = probe(tools, path)
    except FFmpegError as exc:
        result.errors.append(f"invalid audio format: {exc}")
        return result
    stream = info.audio
    if stream is None:
        result.errors.append("no audio stream")
        return result
    result.duration = info.duration or float(stream.get("duration") or 0)
    result.sample_rate = int(stream.get("sample_rate") or 0)
    result.channels = int(stream.get("channels") or 0)
    result.codec = str(stream.get("codec_name") or "")
    if result.duration <= 0:
        result.errors.append("duration is zero")
    if expected_sample_rate and result.sample_rate != expected_sample_rate:
        result.errors.append(f"sample rate {result.sample_rate} != expected {expected_sample_rate}")
    if expected_codec and result.codec != expected_codec:
        result.errors.append(f"codec {result.codec} != expected {expected_codec}")
    if expected_duration and result.duration > 0:
        low = expected_duration * (1 - duration_tolerance_ratio)
        high = expected_duration * (1 + duration_tolerance_ratio)
        if not low <= result.duration <= high:
            message = f"duration {result.duration:.1f}s outside expected {low:.1f}-{high:.1f}s"
            (result.errors if duration_is_error else result.warnings).append(message)
    if check_levels and not result.errors:
        try:
            stats = volume_stats(tools, path)
        except FFmpegError as exc:
            result.errors.append(f"cannot analyse levels: {exc}")
            return result
        result.max_volume_db = stats.get("max_volume")
        result.mean_volume_db = stats.get("mean_volume")
        samples = stats.get("n_samples") or 0
        result.clipped_ratio = (stats.get("histogram_0db", 0) / samples) if samples else 0.0
        if result.mean_volume_db is not None and result.mean_volume_db < -60:
            result.errors.append(f"audio is nearly silent (mean {result.mean_volume_db} dB)")
        if result.clipped_ratio > max_clipped_sample_ratio:
            result.errors.append(f"extreme clipping: {result.clipped_ratio:.4%} of samples at 0 dBFS")
        elif result.max_volume_db is not None and result.max_volume_db >= clipping_threshold_db:
            result.warnings.append(f"peaks reach {result.max_volume_db} dBFS")
    result.ok = not result.errors
    return result
