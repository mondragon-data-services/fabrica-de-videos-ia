"""Trilha ORIGINAL do clipe (Eleven Music, music_v2), instrumental, na duração exata da linha do tempo.

Antes de pagar uma trilha nova, veja se alguma da biblioteca serve (custo zero):
    python clipes/_musica/montar_trilha.py --sugerir "assunto do vídeo"

O plano tem um trecho por segmento do roteiro (cada trecho entre 3 e 120 s, limite do Eleven Music), mais um final curto.
Ajuste BASE (a "receita": estilo, andamento, tom) e, se quiser, os estilos de cada trecho em ESTILOS_POR_SEGMENTO.

Uso: python producao/gerar_musica.py       PAGO; recusa se assets/bgm.mp3 já existe
Saída: assets/bgm.mp3 + producao/musica.json (plano + request-id + custo). Depois: python clipes/_musica/catalogar.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from _comum import chaves  # noqa: E402

# PREENCHER: a receita da trilha (em inglês, como o Eleven Music entende melhor)
BASE = ["warm modern explainer groove", "bright and clean", "optimistic", "light electronic percussion", "soft round bass",
        "plucked synth", "104 bpm", "A minor to C major", "instrumental"]
NEG = ["vocals", "lyrics", "spoken words", "sad", "dark", "horror", "aggressive", "cheesy", "heavy drums", "distorted guitar"]
ESTILOS_POR_SEGMENTO: dict[str, list[str]] = {}  # ex.: {"abertura": ["intriguing pulse", "anticipation"]}
PADRAO_SEGMENTO = ["steady soft groove", "even energy", "space for a voice-over"]
FINAL_S = 3.0


def plano(linha: dict) -> dict:
    segs = linha["segmentos"]
    marcos: list[tuple[str, float, float, list[str]]] = []
    for i, s in enumerate(segs):
        ini = 0.0 if i == 0 else s["ini"]
        fim = segs[i + 1]["ini"] if i + 1 < len(segs) else linha["total"] - FINAL_S
        rotulo = "[Intro]" if i == 0 else "[Outro]" if i == len(segs) - 1 else f"[Main {i}]"
        marcos.append((rotulo, ini, fim, ESTILOS_POR_SEGMENTO.get(s["id"], PADRAO_SEGMENTO)))
    marcos.append(("[End]", linha["total"] - FINAL_S, linha["total"],
                   ["one clean final hit exactly at the end", "short ring out", "resolves to the tonic"]))
    for r, a, b, _ in marcos:
        if not 3.0 <= b - a <= 120.0:
            raise SystemExit(f"{r}: {b - a:.1f} s fora de 3–120 s. Junte ou divida segmentos (ou escreva os trechos à mão).")
    return {"chunks": [{"text": r, "duration_ms": int(round((b - a) * 1000)), "positive_styles": BASE + est,
                        "negative_styles": NEG, "context_adherence": "high"} for r, a, b, est in marcos]}


def main() -> None:
    saida = ROOT / "assets" / "bgm.mp3"
    if saida.exists():
        raise SystemExit(f"{saida.name} já existe (geração paga; apague para refazer)")
    linha = json.loads((ROOT / "producao" / "linha.json").read_text(encoding="utf-8"))
    p = plano(linha)
    r = requests.post("https://api.elevenlabs.io/v1/music", params={"output_format": "mp3_48000_192"},
                      headers={"xi-api-key": chaves.obter("ELEVENLABS_API_KEY"), "Content-Type": "application/json"},
                      json={"composition_plan": p, "model_id": "music_v2"}, timeout=(15, 1200))
    if r.status_code != 200:
        raise SystemExit(f"Falhou ({r.status_code}): {r.text[:700]}")
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_bytes(r.content)  # grava já: geração paga nunca se paga duas vezes
    meta = {"request_id": r.headers.get("request-id"), "credit_cost": r.headers.get("character-cost"), "bytes": len(r.content), "plano": p}
    (ROOT / "producao" / "musica.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("ok", saida, len(r.content), "bytes; custo", meta["credit_cost"])


if __name__ == "__main__":
    main()
