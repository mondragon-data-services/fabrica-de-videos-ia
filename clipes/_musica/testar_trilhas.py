"""Teste A/B de trilhas para UM vídeo: monta a mixagem (voz + trilha com ducking, a mesma do projeto) com a trilha original e com trilhas esticadas da biblioteca,
e mede o que dá para medir sem ouvir. Grava os áudios para você ouvir antes de escolher.

Uso: python clipes/_musica/testar_trilhas.py <clipe> <faixa1> [<faixa2> ...]
Saída: <clipe>/assets/_teste/trilhas/mix_<nome>.m4a (AAC 128k) + resultado.json
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import laco  # noqa: E402
import montar_trilha as mt  # noqa: E402
from _comum import mixar  # noqa: E402

CLIPES = Path(__file__).resolve().parents[1]


def medidas_mix(wav: Path) -> dict:
    out = subprocess.run(["ffmpeg", "-v", "info", "-i", str(wav), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
    resumo = out[out.rfind("Summary:"):]
    pega = lambda chave: next((float(ln.split()[1]) for ln in resumo.splitlines() if ln.strip().startswith(chave)), None)  # noqa: E731
    return {"lufs": pega("I:"), "lra": pega("LRA:"), "pico_real_dbtp": pega("Peak:")}


def qualidade_emendas(trilha: np.ndarray, emendas: list[float], f: float) -> dict:
    """Em cada emenda: variação de nível (dB) entre os 2 s antes e os 2 s depois do crossfade, e o maior salto entre amostras vizinhas dentro dele."""
    sr = laco.SR
    rms = lambda s: 20 * np.log10(np.sqrt(np.mean(s ** 2)) + 1e-9)  # noqa: E731
    saltos, deltas = [], []
    for t in emendas:
        a, b = int(t * sr), int((t + f) * sr)
        antes, depois = trilha[max(a - 2 * sr, 0): a], trilha[b: b + 2 * sr]
        if len(antes) and len(depois):
            deltas.append(round(float(rms(depois) - rms(antes)), 2))
        saltos.append(float(np.max(np.abs(np.diff(trilha[a:b], axis=0)))))
    return {"variacao_de_nivel_db": deltas, "maior_salto_entre_amostras": round(max(saltos), 4) if saltos else None}


def main(clipe: str, faixas: list[str]) -> None:
    raiz = CLIPES / clipe
    linha = json.loads((raiz / "producao" / "linha.json").read_text(encoding="utf-8"))
    total = linha["total"]
    destino = raiz / "assets" / "_teste" / "trilhas"
    destino.mkdir(parents=True, exist_ok=True)
    bib = {e["id"]: e for e in mt.carregar()}
    variantes = [("original", None)] + [(f, f) for f in faixas]
    resultado = {}
    for nome, faixa in variantes:
        with tempfile.TemporaryDirectory(prefix="trilha_") as tmp_:
            tmp = Path(tmp_)
            (tmp / "assets").mkdir()
            (tmp / "producao").mkdir()
            shutil.copy(raiz / "producao" / "linha.json", tmp / "producao" / "linha.json")
            shutil.copy(raiz / "producao" / "roteiro.json", tmp / "producao" / "roteiro.json")
            shutil.copy(raiz / "assets" / "voz_total.wav", tmp / "assets" / "voz_total.wav")
            info: dict = {}
            if faixa is None:
                shutil.copy(raiz / "assets" / "bgm.mp3", tmp / "assets" / "bgm.mp3")
                bgm = laco.ler(tmp / "assets" / "bgm.mp3")
            else:
                saida, info = mt.montar(bib[faixa], total)
                laco.escrever(saida, tmp / "assets" / "bgm.mp3")
                bgm = laco.ler(tmp / "assets" / "bgm.mp3")
                info["emendas_medidas"] = qualidade_emendas(bgm, info["emendas_s"], mt.CROSSFADE_S)
            mixar.main(tmp)
            wav = tmp / "assets" / "audio_mix.wav"
            info["mix"] = medidas_mix(wav)
            m4a = destino / f"mix_{nome}.m4a"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "128k", str(m4a)], check=True)
            info["arquivo"] = str(m4a)
            info["tamanho_mb"] = round(m4a.stat().st_size / 1e6, 1)
            resultado[nome] = info
            print(nome, json.dumps({k: v for k, v in info.items() if k != "arquivo"}, ensure_ascii=False), flush=True)
    (destino / "resultado.json").write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
