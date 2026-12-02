"""Mixagem final: narração + trilha neutra (ducking pela voz) -> assets/audio_mix.wav

A voz manda: a trilha fica baixa e igual do começo ao fim (nenhum candidato ganha música "melhor").
Alvo final: -14 LUFS integrado; pico real -3,4 dBTP por padrão (ou o que `roteiro.json` -> "mix": {"tp": ...} disser).

Uso (no clipe): python producao/mixar.py   (sem custo — só ffmpeg/numpy)

Opções em `roteiro.json` -> "mix" (todas opcionais): "tp" (-3.4), "alvo_trilha" (-23.0, RMS dBFS da trilha sem fala),
"duck" (7.0, quanto a trilha cai quando há fala).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np

SR = 44100
PADRAO = {"tp": -3.4, "alvo_trilha": -23.0, "duck": 7.0}


def ler(caminho: Path, canais: int) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(caminho), "-ac", str(canais), "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype=np.float32)
    return x.reshape(-1, canais) if canais > 1 else x


def ajusta(x: np.ndarray, n: int) -> np.ndarray:
    if len(x) >= n:
        return x[:n]
    return np.pad(x, [(0, n - len(x))] + [(0, 0)] * (x.ndim - 1))


def suave(env: np.ndarray, atq: float, rel: float, fs: float) -> np.ndarray:
    """Filtro de um polo com ataque/soltura distintos."""
    out = np.empty_like(env)
    a, r = np.exp(-1 / (atq * fs)), np.exp(-1 / (rel * fs))
    y = 0.0
    for i, v in enumerate(env):
        k = a if v > y else r
        y = k * y + (1 - k) * v
        out[i] = y
    return out


def opcoes(root: Path) -> dict:
    arquivo = root / "producao" / "roteiro.json"
    extra = json.loads(arquivo.read_text(encoding="utf-8")).get("mix", {}) if arquivo.exists() else {}
    return {**PADRAO, **extra}


def main(root: Path) -> None:
    opc = opcoes(root)
    alvo_trilha, duck, tp = opc["alvo_trilha"], opc["duck"], opc["tp"]
    linha = json.loads((root / "producao" / "linha.json").read_text(encoding="utf-8"))
    total = linha["total"]
    n = int(total * SR)

    voz_tmp = root / "assets" / "_voz_proc.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(root / "assets" / "voz_total.wav"), "-af",
                    "highpass=f=75,acompressor=threshold=-21dB:ratio=2.2:attack=10:release=140:makeup=2,"
                    "loudnorm=I=-16:TP=-2:LRA=9", "-ar", str(SR), str(voz_tmp)], check=True)
    voz = ajusta(ler(voz_tmp, 1), n)
    voz_tmp.unlink()

    bgm = ajusta(ler(root / "assets" / "bgm.mp3", 2), n)
    rms = 20 * np.log10(max(float(np.sqrt(np.mean(bgm ** 2))), 1e-9))
    fs_env = 100
    n_env = int(total * fs_env) + 1
    fala = np.zeros(n_env)
    for s in linha["segmentos"]:
        for p in s["palavras"]:
            a, b = int((p["ini"] - 0.15) * fs_env), int((p["fim"] + 0.35) * fs_env)
            fala[max(a, 0):min(b, n_env)] = 1.0
    env_db = (alvo_trilha - rms) - suave(fala * duck, 0.10, 0.60, fs_env)
    env = np.interp(np.arange(n) / SR, np.arange(n_env) / fs_env, 10 ** (env_db / 20)).astype(np.float32)
    k = np.arange(n)
    env *= np.minimum(1.0, k / (0.3 * SR)).astype(np.float32) * np.minimum(1.0, k[::-1] / (1.0 * SR)).astype(np.float32)
    mix = bgm * env[:, None] + np.stack([voz, voz], axis=1)
    saida = root / "assets" / "audio_mix.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-af",
                    f"alimiter=limit=0.9:level=disabled,loudnorm=I=-14:TP={tp}:LRA=11", "-ar", str(SR), "-c:a", "pcm_s16le",
                    str(saida)], input=mix.astype(np.float32).tobytes(), check=True)
    medida = subprocess.run(["ffmpeg", "-v", "info", "-i", str(saida), "-af", "ebur128=peak=true", "-f", "null", "-"],
                            capture_output=True, text=True).stderr
    print(medida[medida.rfind("Summary:"):].strip()[:500])
