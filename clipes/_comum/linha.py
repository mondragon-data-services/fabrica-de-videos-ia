"""Linha do tempo do Reels: encadeia os segmentos narrados e gera a voz inteira.

Uso (no clipe): python producao/linha.py        (sem custo — só ffmpeg)
Saída: producao/linha.json ({total, segmentos:[{id, ini, fim, chunks, palavras}]} em tempo absoluto) + assets/voz_total.wav

Respiros (segundos) vêm de `roteiro.json` -> "linha": {"inicio": 0.3, "pausa": 0.16, "cauda": 1.6}; sem a chave valem estes padrões:
antes da 1ª fala, entre segmentos e depois da última.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

PADRAO = {"inicio": 0.3, "pausa": 0.16, "cauda": 1.6}


def main(root: Path) -> None:
    rot = json.loads((root / "producao" / "roteiro.json").read_text(encoding="utf-8"))
    tempos = json.loads((root / "producao" / "voz_tempos.json").read_text(encoding="utf-8"))
    opcoes = {**PADRAO, **rot.get("linha", {})}
    inicio, pausa, cauda = opcoes["inicio"], opcoes["pausa"], opcoes["cauda"]

    t, segs = inicio, []
    for s in rot["segmentos"]:
        v = tempos[s["id"]]
        segs.append({"id": s["id"], "ini": round(t, 3), "fim": round(t + v["fala_fim"], 3),
                     "chunks": [{"texto": c["texto"], "ini": round(t + c["ini"], 3), "fim": round(t + c["fim"], 3)} for c in v["chunks"]],
                     "palavras": [{"w": p["w"], "ini": round(t + p["ini"], 3), "fim": round(t + p["fim"], 3)} for p in v["palavras"]]})
        t += v["fala_fim"] + pausa
    total = round(t - pausa + cauda, 2)
    (root / "producao" / "linha.json").write_text(json.dumps({"total": total, "segmentos": segs}, ensure_ascii=False, indent=1),
                                                  encoding="utf-8")
    entradas = [x for s in segs for x in ("-i", str(root / "assets" / "voz" / f"{s['id']}.mp3"))]
    filtro = "".join(f"[{i}:a]adelay={int(s['ini'] * 1000)}:all=1[a{i}];" for i, s in enumerate(segs))
    filtro += "".join(f"[a{i}]" for i in range(len(segs))) + f"amix=inputs={len(segs)}:normalize=0,apad=whole_dur={total}[o]"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *entradas, "-filter_complex", filtro, "-map", "[o]", "-t", str(total),
                    "-ar", "44100", "-ac", "1", str(root / "assets" / "voz_total.wav")], check=True)
    print("total", total, "s;", [(s["id"], s["ini"], s["fim"]) for s in segs])
