"""Free local AI tools in %LOCALAPPDATA%\\video-tools (shared by every toolkit on this machine):

  deep-filter.exe   DeepFilterNet 3 — removes background noise from the voice (fan, AC, keyboard, street, light echo)

Without it the toolkit falls back to the classic FFmpeg chain (afftdn), so a lesson always builds.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import wave
from pathlib import Path

TOOLS = Path(os.environ.get("VIDEO_TOOLS") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "video-tools")
DENOISE_LIMIT_DB = 30      # at most 30 dB of reduction: natural voice, no "underwater" artefacts

# voice: rumble cut, less boom, presence, de-ess, compression, leveling (denoise is DeepFilterNet or afftdn)
VOICE_TAIL = ("equalizer=f=220:t=q:w=1.1:g=-2,equalizer=f=3200:t=q:w=1.4:g=2.5,deesser=i=0.4,"
              "acompressor=threshold=-20dB:ratio=3:attack=8:release=160:makeup=2,dynaudnorm=f=250:g=15:p=0.9:m=8")


# synthetic narration (STYLE.md §9): already clean, so only rumble cut, gentle leveling and a limiter-friendly compressor
NARRATION_CHAIN = ("highpass=f=70,acompressor=threshold=-22dB:ratio=2:attack=10:release=200:makeup=1.5,"
                   "dynaudnorm=f=250:g=15:p=0.9:m=8")


def voice_chain(clean: bool) -> str:
    return "highpass=f=85," + ("" if clean else "afftdn=nr=10:nf=-42:tn=1,") + VOICE_TAIL


def _run(cmd: list) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace")


def denoise(src: Path, dst: Path) -> bool:
    """DeepFilterNet voice (cached by source size/mtime). False when the tool is missing or fails."""
    exe = TOOLS / "deep-filter.exe"
    if not exe.exists():
        return False
    key = dst.with_suffix(".json")
    sig = json.dumps([src.stat().st_size, src.stat().st_mtime, DENOISE_LIMIT_DB])
    if dst.exists() and key.exists() and key.read_text() == sig:
        return True
    tmp = dst.parent / "_deepfilter"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    work = tmp / "voz.wav"
    if _run(["ffmpeg", "-hide_banner", "-y", "-i", src, "-ar", "48000", "-c:a", "pcm_s16le", work]).returncode != 0:
        return False
    r = _run([exe, "-a", DENOISE_LIMIT_DB, "-D", "-o", tmp / "out", work])
    out = tmp / "out" / "voz.wav"
    if r.returncode != 0 or not out.exists():
        print(f"  (DeepFilterNet failed, using afftdn: {(r.stderr or r.stdout)[-200:]})")
        shutil.rmtree(tmp, ignore_errors=True)
        return False
    with wave.open(str(work)) as w:
        n = w.getnframes()
    # the model returns a few ms less at the END (no delay at the start): pad back to the exact length (lip sync)
    ok = _run(["ffmpeg", "-hide_banner", "-y", "-i", out, "-af", f"apad,atrim=end_sample={n}", "-c:a", "pcm_s16le", dst])
    shutil.rmtree(tmp, ignore_errors=True)
    if ok.returncode != 0:
        return False
    key.write_text(sig)
    return True
