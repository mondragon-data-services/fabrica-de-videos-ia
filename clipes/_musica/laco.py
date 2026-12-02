"""Esticar uma trilha para qualquer duração sem emenda audível: acha onde repetir (batidas alinhadas) e junta com fade de potência igual.

Só numpy/scipy/ffmpeg (sem custo). Usado por `montar_trilha.py` e `catalogar.py`.

Ideia: a trilha tem [intro] [miolo] [final]. O miolo é repetido; o ponto de corte `c` do miolo é escolhido onde os últimos F segundos "continuam" o começo do
miolo (correlação do envelope de ataques) e refinado em amostras; a emenda é um crossfade de potência igual de F segundos (padrão do projeto: 4 s).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

SR = 44100


def ler(caminho: Path, sr: int = SR) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(caminho), "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()


def escrever(x: np.ndarray, destino: Path, sr: int = SR, bitrate: str = "192k") -> None:
    """Grava mp3 estéreo (o mesmo formato que o Eleven Music entrega)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    pico = float(np.max(np.abs(x))) or 1.0
    if pico > 0.98:
        x = x * (0.98 / pico)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "2", "-i", "-", "-b:a", bitrate, "-ar", "48000", str(destino)],
                   input=np.ascontiguousarray(x, dtype=np.float32).tobytes(), check=True)


def lufs(caminho: Path) -> float | None:
    out = subprocess.run(["ffmpeg", "-v", "info", "-i", str(caminho), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
    for linha in out[out.rfind("Summary:"):].splitlines():
        if linha.strip().startswith("I:"):
            return float(linha.split()[1])
    return None


# ── envelope de ataques e andamento
def envelope(x: np.ndarray, sr: int = SR, hop: int = 512, nfft: int = 1024) -> tuple[np.ndarray, float]:
    mono = x.mean(axis=1)
    n = 1 + (len(mono) - nfft) // hop
    idx = np.arange(nfft)[None, :] + hop * np.arange(n)[:, None]
    janela = np.hanning(nfft)[None, :]
    mag = np.log1p(np.abs(np.fft.rfft(mono[idx] * janela, axis=1)))
    fluxo = np.maximum(0.0, np.diff(mag, axis=0)).sum(axis=1)
    fluxo = np.concatenate([[0.0], fluxo])
    return fluxo / (fluxo.std() + 1e-9), sr / hop


def andamento(env: np.ndarray, fs: float, faixa: tuple[float, float] = (70.0, 160.0)) -> float:
    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[len(e) - 1:]
    lo, hi = int(fs * 60 / faixa[1]), int(fs * 60 / faixa[0])
    k = lo + int(np.argmax(ac[lo:hi]))
    if 1 <= k < len(ac) - 1:  # interpolação parabólica do pico
        a, b, c = ac[k - 1], ac[k], ac[k + 1]
        k = k + 0.5 * (a - c) / (a - 2 * b + c + 1e-12)
    return 60.0 * fs / k


def _pearson_deslizante(env: np.ndarray, modelo: np.ndarray) -> np.ndarray:
    """Pearson entre `modelo` e cada janela de `env` do mesmo tamanho (índice = início da janela)."""
    m = len(modelo)
    mm = modelo - modelo.mean()
    num = fftconvolve(env, mm[::-1], mode="valid")
    soma = np.concatenate([[0.0], np.cumsum(env)])
    soma2 = np.concatenate([[0.0], np.cumsum(env ** 2)])
    media = (soma[m:] - soma[:-m]) / m
    var = (soma2[m:] - soma2[:-m]) / m - media ** 2
    return num / (m * np.sqrt(np.maximum(var, 1e-12)) * np.sqrt((mm ** 2).mean() + 1e-12))


def ponto_de_laco(x: np.ndarray, ini: float, fim: float, f: float = 4.0, sr: int = SR) -> tuple[float, float]:
    """Melhor fim `c` (s) para o miolo [ini, fim]: o trecho [c-f, c] deve 'continuar' [ini, ini+f]. Devolve (c, correlação)."""
    env, fs = envelope(x, sr)
    janela = int(f * fs) * 2  # 2f de envelope para decidir (batidas e compasso)
    modelo = env[int(ini * fs): int(ini * fs) + janela]
    pontuacao = _pearson_deslizante(env, modelo)  # pontuacao[i] = similaridade da janela que começa em i com o começo do miolo
    # janela que TERMINA em c começa em c - janela/fs: queremos que ela se pareça com o começo do miolo
    candidatos = np.arange(int((ini + (fim - ini) * 0.5) * fs), int(fim * fs) - 1)
    melhor, c_ind = -2.0, candidatos[-1]
    for c in candidatos:
        i = c - janela
        if i < 0 or i >= len(pontuacao):
            continue
        # prefere miolos longos: desempate pequeno a favor de c maior
        s = pontuacao[i] + 1e-4 * (c / len(env))
        if s > melhor:
            melhor, c_ind = s, c
    c = c_ind / fs
    # refino em amostras: alinha a forma de onda (graves) numa folga de ±60 ms
    ref = x[int(ini * sr): int((ini + 2) * sr)].mean(axis=1)
    centro = int(c * sr) - int(2 * sr)
    melhor_l = 0
    folga = int(0.06 * sr)
    seg = x[centro - folga: centro + int(2 * sr) + folga].mean(axis=1)
    cc = fftconvolve(seg, ref[::-1], mode="valid")
    k = int(np.argmax(cc))
    lag = k - folga
    melhor_l = lag
    return c + melhor_l / sr, float(melhor)


# ── montagem
def _cruza(saida: list[np.ndarray], seg: np.ndarray, f: int) -> None:
    """Junta `seg` ao fim de `saida` com crossfade de potência igual de f amostras."""
    atual = np.concatenate(saida) if len(saida) > 1 else saida[0]
    f = min(f, len(atual), len(seg))
    t = np.linspace(0, np.pi / 2, f, dtype=np.float32)[:, None]
    mix = atual[-f:] * np.cos(t) + seg[:f] * np.sin(t)
    saida.clear()
    saida.extend([atual[:-f], mix, seg[f:]])


def esticar(x: np.ndarray, duracao: float, *, intro_fim: float = 0.0, laco: tuple[float, float] | None = None, final_ini: float | None = None,
            f: float = 4.0, fade_final: float = 2.5, sr: int = SR) -> np.ndarray:
    """Trilha de `duracao` s a partir de `x`: toca a intro, repete o miolo `laco` (ini, fim) com crossfade e fecha com o `final` natural
    (x[final_ini:], se dado) ou com fade-out de `fade_final` s."""
    n_alvo = int(round(duracao * sr))
    fa = int(f * sr)
    ini_l, fim_l = (int(laco[0] * sr), int(laco[1] * sr)) if laco else (int(intro_fim * sr), len(x))
    miolo = x[ini_l:fim_l]
    final = x[int(final_ini * sr):] if final_ini is not None else None
    if len(x) >= n_alvo and final is None:  # já cabe: só corta com fade
        saida = x[:n_alvo].copy()
    else:
        corpo = n_alvo - (len(final) - fa if final is not None else 0)
        partes = [x[:fim_l].copy()]
        while sum(len(p) for p in partes) < corpo + fa:
            _cruza(partes, miolo.copy(), fa)
        atual = np.concatenate(partes)[:max(corpo, fa + 1)]
        if final is not None:
            partes = [atual]
            _cruza(partes, final.copy(), fa)
            atual = np.concatenate(partes)
        saida = atual[:n_alvo] if len(atual) >= n_alvo else np.pad(atual, ((0, n_alvo - len(atual)), (0, 0)))
    fade = int(fade_final * sr)
    saida = saida.copy()
    saida[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
    return saida


def emendas(duracao: float, laco: tuple[float, float], f: float, tam_final: float = 0.0) -> list[float]:
    """Instantes (s) do começo de cada emenda da trilha esticada (para conferir de ouvido)."""
    passo = (laco[1] - laco[0]) - f
    t, out = laco[1] - f, []
    while t < duracao - tam_final - f:
        out.append(round(t, 1))
        t += passo
    return out
