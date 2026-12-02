"""Original procedural music beds and soft SFX synthesized locally with FFmpeg.

Gives the pipeline a license-clean starting library (nothing is downloaded from the internet).
Replace or extend with commercially licensed tracks by editing assets/music/library.json.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from kids_story_factory.utils import atomic_write_json, utc_now_iso
from kids_story_factory.video.ffmpeg import FFmpegTools, run_ffmpeg

LICENSE = "Original work synthesized by kids_story_factory (FFmpeg); no third-party rights"
SOURCE = "procedural:kids_story_factory/audio/procedural.py"


@dataclass(frozen=True)
class Recipe:
    id: str
    file: str
    moods: tuple[str, ...]
    duration: float
    lavfi: str
    filters: str


def _pad(chords: list[tuple[float, float, float]], segment: float, amplitude: float) -> str:
    """Slow chord pad: each chord breathes in/out over `segment` seconds (envelope is 0 at boundaries → loops cleanly)."""
    cycle = segment * len(chords)
    env = f"pow(sin(PI*mod(t,{segment})/{segment}),1.5)"

    def note(k: int) -> str:
        expr = str(chords[-1][k])
        for i in range(len(chords) - 2, -1, -1):
            expr = f"if(lt(mod(t,{cycle}),{segment * (i + 1)}),{chords[i][k]},{expr})"
        return expr

    voices = "+".join(f"sin(2*PI*({note(k)})*t)" for k in range(3))
    return f"{amplitude}*{env}*({voices})/3"


MUSIC: list[Recipe] = [
    Recipe("calm_pad", "calm_pad.mp3", ("calm", "bedtime", "gentle", "soft"), 64.0,
           _pad([(220.0, 277.18, 329.63), (174.61, 220.0, 261.63), (130.81, 164.81, 196.0), (196.0, 246.94, 293.66)],
                8.0, 0.5),
           "lowpass=f=1800,aecho=0.8:0.7:120|240:0.35|0.2,volume=0.9"),
    Recipe("dreamy_pad", "dreamy_pad.mp3", ("dreamy", "magical", "wonder", "space"), 64.0,
           _pad([(261.63, 329.63, 392.0), (220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (196.0, 246.94, 293.66)],
                8.0, 0.45),
           "lowpass=f=2600,aecho=0.8:0.8:300|600:0.4|0.25,chorus=0.6:0.9:50:0.4:0.25:2,volume=0.9"),
    Recipe("playful_bells", "playful_bells.mp3", ("playful", "happy", "cheerful", "adventure"), 32.0,
           "0.35*exp(-4*mod(t,0.5))*sin(2*PI*(if(lt(mod(t,4),1),523.25,if(lt(mod(t,4),2),659.25,"
           "if(lt(mod(t,4),3),783.99,659.25))))*t)*pow(sin(PI*mod(t,16)/16),0.3)",
           "lowpass=f=4000,aecho=0.8:0.6:180:0.3,volume=0.8"),
]

SFX: list[Recipe] = [
    Recipe("sparkle", "sparkle.mp3", ("magic", "twinkle"), 2.5,
           "0.3*exp(-2.2*t)*(sin(2*PI*(1800+900*t)*t)*0.5+sin(2*PI*(2400+700*t)*t)*0.3)", "aecho=0.8:0.7:90:0.3"),
    Recipe("wind", "wind.mp3", ("wind", "breeze"), 6.0, "noise:brown", "lowpass=f=500,tremolo=f=0.3:d=0.6,afade=t=in:d=1.5,afade=t=out:st=4.5:d=1.5,volume=0.6"),
    Recipe("rain", "rain.mp3", ("rain",), 6.0, "noise:pink", "highpass=f=1200,lowpass=f=6000,afade=t=in:d=1,afade=t=out:st=5:d=1,volume=0.35"),
    Recipe("birds", "birds.mp3", ("birds", "morning", "forest"), 4.0,
           "0.25*if(lt(mod(t,1.3),0.18),sin(2*PI*(3200+1500*sin(2*PI*14*t))*t)*exp(-12*mod(t,1.3)),0)",
           "highpass=f=1500,aecho=0.8:0.6:60:0.2"),
    Recipe("footsteps", "footsteps.mp3", ("steps", "walk"), 3.0,
           "0.5*if(lt(mod(t,0.55),0.07),sin(2*PI*90*t)*exp(-40*mod(t,0.55)),0)", "lowpass=f=900,volume=0.8"),
]


def _render(tools: FFmpegTools, recipe: Recipe, output: Path) -> None:
    if recipe.lavfi.startswith("noise:"):
        source = f"anoisesrc=color={recipe.lavfi.split(':', 1)[1]}:amplitude=0.4:sample_rate=48000:d={recipe.duration}"
    else:
        source = f"aevalsrc='{recipe.lavfi}':s=48000:d={recipe.duration}"
    command = [tools.ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", source,
               "-af", f"{recipe.filters},aformat=channel_layouts=stereo", "-c:a", "libmp3lame", "-b:a", "192k",
               str(output)]
    run_ffmpeg(command, timeout=300, description=f"procedural {recipe.id}")


def _write_library(directory: Path, recipes: list[Recipe], force: bool, tools: FFmpegTools) -> list[str]:
    directory.mkdir(parents=True, exist_ok=True)
    library_path = directory / "library.json"
    existing = json.loads(library_path.read_text(encoding="utf-8")) if library_path.exists() else {"assets": []}
    known = {entry.get("file") for entry in existing.get("assets", [])}
    created = []
    for recipe in recipes:
        output = directory / recipe.file
        if force or not output.exists():
            _render(tools, recipe, output)
            created.append(recipe.file)
        if recipe.file not in known:
            existing["assets"].append({
                "id": recipe.id, "file": recipe.file, "source": SOURCE, "license": LICENSE, "commercial_use": True,
                "attribution_required": False, "attribution_text": "", "moods": list(recipe.moods),
                "added_at": utc_now_iso(),
            })
    existing["_note"] = ("Only list assets with a license compatible with commercial use. "
                         "Required fields: file, source, license, commercial_use, attribution_required.")
    atomic_write_json(library_path, existing)
    return created


def generate_default_assets(tools: FFmpegTools, assets_dir: Path, force: bool = False) -> dict[str, list[str]]:
    return {"music": _write_library(assets_dir / "music", MUSIC, force, tools),
            "sfx": _write_library(assets_dir / "sfx", SFX, force, tools)}
