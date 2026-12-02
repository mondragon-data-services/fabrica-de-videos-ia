"""FFmpeg / FFprobe integration.

Command builders are pure functions returning argument lists (unit-testable);
`run_ffmpeg` executes with a timeout and raises FFmpegError with the stderr tail.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kids_story_factory.logging_config import get_logger

logger = get_logger(__name__)

MOTIONS = ("slow_zoom_in", "slow_zoom_out", "pan_left", "pan_right", "vertical_up", "vertical_down", "static")


class FFmpegError(RuntimeError):
    def __init__(self, message: str, *, command: list[str] | None = None, stderr: str = "") -> None:
        super().__init__(message)
        self.command = command or []
        self.stderr = stderr


class FFmpegNotFound(FFmpegError):
    pass


@dataclass(frozen=True)
class FFmpegTools:
    ffmpeg: str
    ffprobe: str


def resolve_tools(ffmpeg_path: str | None = None, ffprobe_path: str | None = None) -> FFmpegTools:
    """Resolve binaries from explicit config/env, then PATH, then the WinGet links folder on Windows."""

    def find(explicit: str | None, name: str) -> str:
        if explicit:
            if Path(explicit).exists() or shutil.which(explicit):
                return explicit
            raise FFmpegNotFound(f"{name} not found at configured path: {explicit}")
        located = shutil.which(name)
        if located:
            return located
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidate = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
            if candidate.exists():
                return str(candidate)
        raise FFmpegNotFound(f"{name} not found. Install FFmpeg and add it to PATH or set {name.upper()}_PATH")

    return FFmpegTools(ffmpeg=find(ffmpeg_path, "ffmpeg"), ffprobe=find(ffprobe_path, "ffprobe"))


def run_ffmpeg(command: list[str], *, timeout: float, description: str) -> subprocess.CompletedProcess[str]:
    logger.debug("ffmpeg %s: %s", description, " ".join(command))
    try:
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"ffmpeg timed out after {timeout}s during {description}", command=command) from exc
    except FileNotFoundError as exc:
        raise FFmpegNotFound(f"ffmpeg binary not found: {command[0]}", command=command) from exc
    if completed.returncode != 0:
        tail = "\n".join(completed.stderr.strip().splitlines()[-15:])
        raise FFmpegError(f"ffmpeg failed during {description} (exit {completed.returncode}): {tail}",
                          command=command, stderr=completed.stderr)
    return completed


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------


@dataclass
class MediaInfo:
    path: str
    duration: float
    format_name: str
    size_bytes: int
    bit_rate: int
    streams: list[dict[str, Any]] = field(default_factory=list)

    @property
    def video(self) -> dict[str, Any] | None:
        return next((s for s in self.streams if s.get("codec_type") == "video"), None)

    @property
    def audio(self) -> dict[str, Any] | None:
        return next((s for s in self.streams if s.get("codec_type") == "audio"), None)

    @property
    def fps(self) -> float | None:
        stream = self.video
        if not stream:
            return None
        rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1"
        num, _, den = rate.partition("/")
        try:
            return float(num) / float(den or 1) if float(den or 1) else None
        except ValueError:
            return None


def probe(tools: FFmpegTools, path: Path, timeout: float = 120) -> MediaInfo:
    command = [tools.ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"ffprobe timed out on {path}", command=command) from exc
    if completed.returncode != 0:
        raise FFmpegError(f"ffprobe failed on {path}: {completed.stderr.strip()[-500:]}", command=command,
                          stderr=completed.stderr)
    data = json.loads(completed.stdout or "{}")
    fmt = data.get("format", {})
    return MediaInfo(
        path=str(path),
        duration=float(fmt.get("duration") or 0.0),
        format_name=fmt.get("format_name", ""),
        size_bytes=int(fmt.get("size") or 0),
        bit_rate=int(fmt.get("bit_rate") or 0),
        streams=data.get("streams", []),
    )


_VOLUME_RE = {
    "mean_volume": re.compile(r"mean_volume:\s*(-?[\d.]+|-inf) dB"),
    "max_volume": re.compile(r"max_volume:\s*(-?[\d.]+|-inf) dB"),
    "n_samples": re.compile(r"n_samples:\s*(\d+)"),
    "histogram_0db": re.compile(r"histogram_0db:\s*(\d+)"),
}


def volume_stats(tools: FFmpegTools, path: Path, timeout: float = 300) -> dict[str, float]:
    """Peak/mean level and count of samples at 0 dBFS (clipping indicator) via volumedetect."""
    command = [tools.ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-af", "volumedetect", "-vn", "-sn",
               "-dn", "-f", "null", "-"]
    completed = run_ffmpeg(command, timeout=timeout, description="volumedetect")
    stats: dict[str, float] = {}
    for key, pattern in _VOLUME_RE.items():
        match = pattern.search(completed.stderr)
        if match:
            value = match.group(1)
            stats[key] = float("-inf") if value == "-inf" else float(value)
    stats.setdefault("histogram_0db", 0.0)
    return stats


# ---------------------------------------------------------------------------
# Ken Burns clip
# ---------------------------------------------------------------------------


def kenburns_filter(*, motion: str, frames: int, width: int, height: int, fps: int, supersample: int = 2,
                    max_zoom: float = 1.12, pan_zoom: float = 1.10) -> str:
    """scale -> zoompan (crop window moving slowly) -> output size. Eased so motion starts/ends gently."""
    if motion not in MOTIONS:
        raise ValueError(f"unknown motion '{motion}'")
    last = max(frames - 1, 1)
    progress = f"((1-cos(PI*on/{last}))/2)"
    center_x = "(iw-iw/zoom)/2"
    center_y = "(ih-ih/zoom)/2"
    zoom_delta = max_zoom - 1.0
    if motion == "slow_zoom_in":
        z, x, y = f"1+{zoom_delta:.4f}*{progress}", center_x, center_y
    elif motion == "slow_zoom_out":
        z, x, y = f"{max_zoom:.4f}-{zoom_delta:.4f}*{progress}", center_x, center_y
    elif motion == "pan_right":
        z, x, y = f"{pan_zoom:.4f}", f"(iw-iw/zoom)*{progress}", center_y
    elif motion == "pan_left":
        z, x, y = f"{pan_zoom:.4f}", f"(iw-iw/zoom)*(1-{progress})", center_y
    elif motion == "vertical_up":
        z, x, y = f"{pan_zoom:.4f}", center_x, f"(ih-ih/zoom)*(1-{progress})"
    elif motion == "vertical_down":
        z, x, y = f"{pan_zoom:.4f}", center_x, f"(ih-ih/zoom)*{progress}"
    else:
        z, x, y = "1", "0", "0"
    scaled_w, scaled_h = width * supersample, height * supersample
    return (
        f"scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={scaled_w}:{scaled_h},setsar=1,"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps={fps},"
        f"format=yuv420p"
    )


def build_kenburns_clip_cmd(tools: FFmpegTools, *, image: Path, output: Path, duration: float, motion: str,
                            width: int, height: int, fps: int, supersample: int, max_zoom: float, pan_zoom: float,
                            codec: str = "libx264", preset: str = "medium", crf: int = 14) -> list[str]:
    frames = max(1, round(duration * fps))
    vf = kenburns_filter(motion=motion, frames=frames, width=width, height=height, fps=fps,
                         supersample=supersample, max_zoom=max_zoom, pan_zoom=pan_zoom)
    return [
        tools.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(image),
        "-vf", vf,
        "-frames:v", str(frames),
        "-r", str(fps),
        "-c:v", codec, "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
        "-an", str(output),
    ]


# ---------------------------------------------------------------------------
# Transitions and final mux
# ---------------------------------------------------------------------------


def xfade_offsets(durations: list[float], transition_seconds: float) -> list[float]:
    """Start time of each clip on the output timeline when consecutive clips overlap by `transition_seconds`."""
    offsets, cursor = [], 0.0
    for index, duration in enumerate(durations):
        offsets.append(round(cursor, 6))
        cursor += duration - (transition_seconds if index < len(durations) - 1 else 0.0)
    return offsets


def total_duration(durations: list[float], transition_seconds: float) -> float:
    if not durations:
        return 0.0
    return round(sum(durations) - transition_seconds * (len(durations) - 1), 6)


def build_transition_filter(*, durations: list[float], transition: str, transition_seconds: float, fps: int,
                            fade_in: float, fade_out: float) -> tuple[str, str]:
    """Filtergraph joining N clips. Returns (filter_complex, output_label)."""
    count = len(durations)
    if count == 0:
        raise ValueError("at least one clip is required")
    parts = [f"[{i}:v]fps={fps},settb=AVTB,format=yuv420p,setsar=1[c{i}]" for i in range(count)]
    effective_t = transition_seconds if transition != "none" else 0.0
    if count == 1:
        current = "c0"
    elif transition == "none":
        inputs = "".join(f"[c{i}]" for i in range(count))
        parts.append(f"{inputs}concat=n={count}:v=1:a=0[joined]")
        current = "joined"
    else:
        kind = "fade" if transition == "crossfade" else "fadeblack"
        offsets = xfade_offsets(durations, effective_t)
        current = "c0"
        for i in range(1, count):
            label = f"x{i}"
            parts.append(f"[{current}][c{i}]xfade=transition={kind}:duration={effective_t:.3f}:"
                         f"offset={offsets[i]:.3f}[{label}]")
            current = label
    total = total_duration(durations, effective_t)
    fades = []
    if fade_in > 0:
        fades.append(f"fade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0:
        fades.append(f"fade=t=out:st={max(0.0, total - fade_out):.3f}:d={fade_out:.3f}")
    fades.append("format=yuv420p")
    parts.append(f"[{current}]{','.join(fades)}[vout]")
    return ";".join(parts), "vout"


def build_final_render_cmd(tools: FFmpegTools, *, clips: list[Path], durations: list[float], audio: Path,
                           output: Path, transition: str, transition_seconds: float, fps: int, fade_in: float,
                           fade_out: float, codec: str, preset: str, crf: int, max_bitrate: str, buffer_size: str,
                           audio_codec: str, audio_bitrate: str, audio_sample_rate: int,
                           filter_script: Path | None = None) -> list[str]:
    graph, label = build_transition_filter(durations=durations, transition=transition,
                                           transition_seconds=transition_seconds, fps=fps, fade_in=fade_in,
                                           fade_out=fade_out)
    total = total_duration(durations, transition_seconds if transition != "none" else 0.0)
    command = [tools.ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for clip in clips:
        command += ["-i", str(clip)]
    command += ["-i", str(audio)]
    if filter_script is not None:
        filter_script.write_text(graph, encoding="utf-8")
        command += ["-/filter_complex", str(filter_script)]
    else:
        command += ["-filter_complex", graph]
    command += [
        "-map", f"[{label}]", "-map", f"{len(clips)}:a:0",
        "-c:v", codec, "-preset", preset, "-crf", str(crf), "-maxrate", max_bitrate, "-bufsize", buffer_size,
        "-pix_fmt", "yuv420p", "-profile:v", "high", "-r", str(fps), "-g", str(fps * 2), "-bf", "2",
        "-c:a", audio_codec, "-b:a", audio_bitrate, "-ar", str(audio_sample_rate), "-ac", "2",
        "-t", f"{total:.3f}",
        "-movflags", "+faststart",
        str(output),
    ]
    return command


# ---------------------------------------------------------------------------
# Audio builders
# ---------------------------------------------------------------------------


def build_narration_timeline_cmd(tools: FFmpegTools, *, scene_audio: list[Path], starts: list[float],
                                 total: float, output: Path, sample_rate: int = 48000) -> list[str]:
    """Place each scene narration at its absolute start time (never cut) and pad to the video length."""
    if len(scene_audio) != len(starts):
        raise ValueError("scene_audio and starts must have the same length")
    command = [tools.ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for path in scene_audio:
        command += ["-i", str(path)]
    parts = []
    for i, start in enumerate(starts):
        delay_ms = max(0, round(start * 1000))
        parts.append(f"[{i}:a]aresample={sample_rate},aformat=sample_fmts=fltp:channel_layouts=stereo,"
                     f"adelay={delay_ms}|{delay_ms}[n{i}]")
    inputs = "".join(f"[n{i}]" for i in range(len(starts)))
    parts.append(f"{inputs}amix=inputs={len(starts)}:normalize=0:duration=longest,"
                 f"apad=whole_dur={total:.3f},atrim=0:{total:.3f}[out]")
    command += ["-filter_complex", ";".join(parts), "-map", "[out]", "-c:a", "pcm_s16le",
                "-ar", str(sample_rate), "-ac", "2", str(output)]
    return command


def build_mix_cmd(tools: FFmpegTools, *, narration: Path, total: float, output: Path, music: Path | None,
                  music_volume_db: float, music_fade_in: float, music_fade_out: float, ducking: bool,
                  sfx: list[tuple[Path, float]], sfx_volume_db: float, loudness_lufs: float, true_peak_db: float,
                  audio_codec: str = "aac", audio_bitrate: str = "192k", sample_rate: int = 48000) -> list[str]:
    """Narration > SFX > Music. Music ducks under the voice, fades in/out; final loudness normalization."""
    fmt = f"aresample={sample_rate},aformat=sample_fmts=fltp:channel_layouts=stereo"
    command = [tools.ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(narration)]
    parts: list[str] = []
    mix_inputs: list[str] = []
    next_input = 1
    if music is not None and ducking:
        parts.append(f"[0:a]{fmt},asplit=2[narr][side]")
    else:
        parts.append(f"[0:a]{fmt}[narr]")
    mix_inputs.append("[narr]")

    if music is not None:
        command += ["-stream_loop", "-1", "-i", str(music)]
        fade_out_start = max(0.0, total - music_fade_out)
        parts.append(
            f"[{next_input}:a]{fmt},atrim=0:{total:.3f},asetpts=PTS-STARTPTS,volume={music_volume_db}dB,"
            f"afade=t=in:st=0:d={music_fade_in:.3f},afade=t=out:st={fade_out_start:.3f}:d={music_fade_out:.3f}[mus]"
        )
        if ducking:
            parts.append("[mus][side]sidechaincompress=threshold=0.03:ratio=4:attack=150:release=900:makeup=1[musd]")
            mix_inputs.append("[musd]")
        else:
            mix_inputs.append("[mus]")
        next_input += 1

    for index, (path, start) in enumerate(sfx):
        command += ["-i", str(path)]
        delay_ms = max(0, round(start * 1000))
        parts.append(f"[{next_input}:a]{fmt},volume={sfx_volume_db}dB,afade=t=in:st=0:d=0.3,"
                     f"adelay={delay_ms}|{delay_ms}[sfx{index}]")
        mix_inputs.append(f"[sfx{index}]")
        next_input += 1

    if len(mix_inputs) > 1:
        parts.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:normalize=0:duration=first[mixed]")
        mixed = "[mixed]"
    else:
        mixed = "[narr]"
    parts.append(f"{mixed}loudnorm=I={loudness_lufs}:TP={true_peak_db}:LRA=11,{fmt},"
                 f"apad=whole_dur={total:.3f},atrim=0:{total:.3f}[out]")
    command += ["-filter_complex", ";".join(parts), "-map", "[out]", "-c:a", audio_codec, "-b:a", audio_bitrate,
                "-ar", str(sample_rate), "-ac", "2", str(output)]
    return command


def build_music_bed_cmd(tools: FFmpegTools, *, music: Path, track_seconds: float, total: float, crossfade: float,
                        loudness_lufs: float, output: Path, sample_rate: int = 48000) -> list[str]:
    """Repeat a track with crossfades until it covers `total` seconds, then normalize it to `loudness_lufs`.

    A normalized bed makes audio.music_volume_db mean the same thing for quiet library pads and loud generated songs.
    """
    fade = max(0.0, min(crossfade, track_seconds / 3))
    step = max(0.001, track_seconds - fade)
    repeats = max(1, math.ceil(max(0.0, total - fade) / step)) if total > track_seconds else 1
    fmt = f"aresample={sample_rate},aformat=sample_fmts=fltp:channel_layouts=stereo"
    command = [tools.ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    parts = []
    for index in range(repeats):
        command += ["-i", str(music)]
        parts.append(f"[{index}:a]{fmt}[t{index}]")
    current = "[t0]"
    for index in range(1, repeats):
        label = f"[x{index}]"
        parts.append(f"{current}[t{index}]acrossfade=d={fade:.3f}:c1=tri:c2=tri{label}")
        current = label
    parts.append(f"{current}atrim=0:{total:.3f},loudnorm=I={loudness_lufs}:TP=-2:LRA=11,{fmt}[bed]")
    return command + ["-filter_complex", ";".join(parts), "-map", "[bed]", "-c:a", "flac", "-ar", str(sample_rate),
                      str(output)]


def build_tone_cmd(tools: FFmpegTools, *, output: Path, duration: float, expression: str, sample_rate: int = 44100,
                   codec_args: list[str] | None = None) -> list[str]:
    """Synthesize audio from an aevalsrc expression (mock narration, procedural music/SFX)."""
    return [
        tools.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"aevalsrc='{expression}':s={sample_rate}:d={duration:.3f}",
        *(codec_args or ["-c:a", "libmp3lame", "-b:a", "128k"]),
        str(output),
    ]
