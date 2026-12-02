"""Narração do Reels (ElevenLabs, voz masculina; modelo e tempo em roteiro.json), um arquivo por segmento + tempos por trecho.

Uso (no clipe): python producao/narrar.py [id ...]      (PAGO; nunca regera o que já existe — apague o mp3 e a entrada para refazer)
Saída: assets/voz/<id>.mp3  +  producao/voz_tempos.json  ({id: {texto, duracao, chunks:[{texto,ini,fim}], palavras:[...]}})
O '|' no texto marca os trechos e não vai para a voz.

O eleven_v3 ignora `speed` (medido em 11/10/2026), então a voz é acelerada depois de gerada com o atempo do ffmpeg
(mesmo tom) e os tempos por palavra são divididos pelo mesmo fator. O áudio original pago fica em assets/voz/_original/.
"""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import requests

try:
    from . import chaves
except ImportError:  # carregado como módulo solto (testes)
    import chaves  # type: ignore[no-redef]


@dataclass(frozen=True)
class Pasta:
    """Onde o clipe guarda a voz: derivado da pasta do clipe."""
    saida: Path
    original: Path
    tempos: Path
    tempo: float

    @classmethod
    def de(cls, root: Path, rot: dict) -> "Pasta":
        saida = root / "assets" / "voz"
        return cls(saida=saida, original=saida / "_original", tempos=root / "producao" / "voz_tempos.json",
                   tempo=float(rot["voz"].get("tempo", 1.0)))


def duracao(caminho: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(caminho)],
                                capture_output=True, text=True).stdout.strip())


def texto_do_segmento(seg: dict) -> str:
    return " ".join(p.strip() for p in seg["texto"].split("|"))


def narrar(seg: dict, voice_id: str, modelo: str, key: str, pasta: Pasta) -> dict:
    partes = [p.strip() for p in seg["texto"].split("|")]
    texto = " ".join(partes)
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
        params={"output_format": "mp3_44100_128"},
        headers={"xi-api-key": key, "Content-Type": "application/json"},
        json={"text": texto, "model_id": modelo, "language_code": "pt",
              "voice_settings": {"stability": 0.5, "similarity_boost": 0.8, "style": 0.2, "use_speaker_boost": True}},
        timeout=(15, 300))
    if r.status_code != 200:
        raise SystemExit(f"falhou ({r.status_code}) {r.text[:400]}")
    j = r.json()
    bruto = pasta.original / f"{seg['id']}.mp3"
    bruto.write_bytes(base64.b64decode(j["audio_base64"]))  # grava já: não se paga duas vezes
    destino = pasta.saida / f"{seg['id']}.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(bruto), "-filter:a", f"atempo={pasta.tempo:.4f}", "-ar", "44100",
                    "-b:a", "128k", str(destino)], check=True)
    al = j["alignment"]
    ini = [t / pasta.tempo for t in al["character_start_times_seconds"]]
    fim = [t / pasta.tempo for t in al["character_end_times_seconds"]]
    chunks, pos = [], 0
    for p in partes:
        a = texto.index(p, pos)
        b = a + len(p) - 1
        chunks.append({"texto": p, "ini": round(ini[a], 3), "fim": round(fim[b], 3)})
        pos = b + 1
    palavras = [{"w": m.group(0), "ini": round(ini[m.start()], 3), "fim": round(fim[m.end() - 1], 3)}
                for m in re.finditer(r"\S+", texto)]
    return {"texto": texto, "duracao": round(duracao(destino), 3), "fala_fim": chunks[-1]["fim"], "chunks": chunks,
            "palavras": palavras, "chars": len(texto), "tempo": pasta.tempo}


def main(root: Path, argv: list[str] | None = None) -> None:
    rot = json.loads((root / "producao" / "roteiro.json").read_text(encoding="utf-8"))
    pasta = Pasta.de(root, rot)
    so = set(sys.argv[1:] if argv is None else argv)
    pasta.original.mkdir(parents=True, exist_ok=True)
    tempos = json.loads(pasta.tempos.read_text(encoding="utf-8")) if pasta.tempos.exists() else {}
    key = chaves.obter("ELEVENLABS_API_KEY")
    for seg in rot["segmentos"]:
        if so and seg["id"] not in so:
            continue
        if seg["id"] in tempos and (pasta.saida / f"{seg['id']}.mp3").exists() and tempos[seg["id"]]["texto"] == texto_do_segmento(seg):
            print("já existe:", seg["id"])
            continue
        tempos[seg["id"]] = narrar(seg, rot["voz"]["voice_id"], rot["voz"]["modelo"], key, pasta)
        pasta.tempos.write_text(json.dumps(tempos, ensure_ascii=False, indent=1), encoding="utf-8")
        print("ok", seg["id"], tempos[seg["id"]]["fala_fim"], "s", tempos[seg["id"]]["chars"], "caracteres")
    print("fala total:", round(sum(t["fala_fim"] for t in tempos.values()), 2), "s;",
          sum(t["chars"] for t in tempos.values()), "caracteres")
