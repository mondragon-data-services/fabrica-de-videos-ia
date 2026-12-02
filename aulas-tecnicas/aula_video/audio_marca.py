"""Assinatura sonora da marca: brand/audio/bed.mp3 (trilha de fundo em loop), intro.mp3 (vinheta da abertura) e
whoosh.mp3 (transição dos capítulos).

    python aula.py marca-audio              gera com a SUA chave ElevenLabs (Music + Sound Effects), ~2.000 créditos
    python aula.py marca-audio --sintetico  gera versões simples com o FFmpeg, sem chave e sem custo (para testar)

Também pode usar arquivos seus (trilha original ou com licença que permita uso comercial): basta salvar com esses
nomes em brand/audio/. Nada é gerado de novo sem --force.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from aula_video.config import BRAND
from aula_video.marca import api_key

AUDIO = BRAND / "audio"
FILES = ("bed.mp3", "intro.mp3", "whoosh.mp3")
API = "https://api.elevenlabs.io/v1"
NEGATIVE = ["vocals", "singing", "lyrics", "spoken word", "aggressive", "heavy metal", "dark horror"]


def missing() -> list[str]:
    return [f for f in FILES if not (AUDIO / f).exists()]


def ensure() -> None:
    """Chamado antes de mixar: explica o que fazer se a assinatura sonora ainda não existe."""
    falta = missing()
    if falta:
        raise SystemExit(f"Faltam os áudios da marca em brand/audio/: {', '.join(falta)}.\n"
                         "  Gere com `python aula.py marca-audio` (ElevenLabs) ou `python aula.py marca-audio --sintetico`"
                         " (sem chave), ou salve arquivos seus com esses nomes.")


def _post(path: str, payload: dict, params: dict | None = None, timeout: int = 600) -> bytes:
    import requests

    r = requests.post(f"{API}{path}", params=params or {}, json=payload, timeout=(15, timeout),
                      headers={"xi-api-key": api_key(), "Content-Type": "application/json", "Accept": "audio/mpeg"})
    if r.status_code != 200 or "json" in r.headers.get("content-type", ""):
        raise SystemExit(f"ElevenLabs {path} respondeu {r.status_code}: {r.text[:400]}\n"
                         "Confira se a sua chave tem permissão para Music e Sound Effects.")
    return r.content


def _ffmpeg(args: list[str], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args, "-c:a", "libmp3lame", "-b:a", "192k",
                    str(out)], check=True)


def synthetic(name: str, out: Path) -> None:
    """Versões simples, sem chave: servem para testar o fluxo; troque depois por uma trilha de verdade."""
    if name == "bed.mp3":  # acorde suave (lá menor com sétima) com leve pulsação, 60 s em loop
        notes = [220.0, 261.63, 329.63, 392.0]
        expr = "+".join(f"0.05*sin(2*PI*{f}*t)" for f in notes)
        _ffmpeg(["-f", "lavfi", "-i", f"aevalsrc='({expr})*(0.75+0.25*sin(2*PI*0.5*t))':s=48000:d=60",
                 "-af", "lowpass=f=2500,aformat=channel_layouts=stereo"], out)
    elif name == "intro.mp3":  # sino curto subindo
        _ffmpeg(["-f", "lavfi", "-i", "aevalsrc='0.3*sin(2*PI*(440+220*t)*t)*exp(-1.6*t)':s=48000:d=3",
                 "-af", "aecho=0.6:0.5:60:0.3,aformat=channel_layouts=stereo"], out)
    else:  # whoosh: ruído rosa filtrado
        _ffmpeg(["-f", "lavfi", "-i", "anoisesrc=d=0.9:c=pink:r=48000:a=0.6",
                 "-af", "highpass=f=300,lowpass=f=6000,afade=t=in:st=0:d=0.35,afade=t=out:st=0.4:d=0.5,"
                        "aecho=0.6:0.4:40:0.3,volume=0.8,aformat=channel_layouts=stereo"], out)


def eleven(name: str, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if name == "bed.mp3":
        plan = {"chunks": [{"text": "[Loop] instrumental", "duration_ms": 120000,
                            "positive_styles": ["warm lo-fi study beat", "soft electric piano", "mellow bass",
                                                "calm and focused background for a technical lesson", "84 BPM",
                                                "seamless loop", "instrumental"],
                            "negative_styles": NEGATIVE + ["drops", "big build-ups", "loud"],
                            "context_adherence": "high"}]}
        audio = _post("/music", {"composition_plan": plan, "respect_sections_durations": True, "model_id": "music_v2_5"},
                      params={"output_format": "mp3_44100_192"})
    elif name == "intro.mp3":
        audio = _post("/sound-generation", {"text": "short modern tech logo sting, bright synth rise and soft impact",
                                            "duration_seconds": 3.0, "prompt_influence": 0.5},
                      params={"output_format": "mp3_44100_192"}, timeout=180)
    else:
        audio = _post("/sound-generation", {"text": "fast soft airy whoosh transition, clean, no tail",
                                            "duration_seconds": 1.0, "prompt_influence": 0.7},
                      params={"output_format": "mp3_44100_192"}, timeout=180)
    out.write_bytes(audio)


def generate(force: bool = False, synthetic_only: bool = False) -> None:
    for name in FILES:
        out = AUDIO / name
        if out.exists() and not force:
            print(f"  já existe: brand/audio/{name}")
            continue
        (synthetic if synthetic_only else eleven)(name, out)
        print(f"  gerado: brand/audio/{name}{' (sintético)' if synthetic_only else ''}")
