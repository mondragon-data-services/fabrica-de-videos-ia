"""Monta a trilha (bgm.mp3) de um clipe a partir de uma trilha JÁ PAGA da biblioteca (custo zero), esticando-a para a duração do vídeo.

Uso:
  python clipes/_musica/montar_trilha.py --sugerir "tutorial didático passo a passo"        lista as faixas por assunto parecido
  python clipes/_musica/montar_trilha.py --faixa <id> --clipe <pasta-do-clipe>              cria <clipe>/assets/bgm.mp3 (recusa se já existe, a menos que --forcar)
  python clipes/_musica/montar_trilha.py --faixa <id> --duracao 385.69 --saida teste.mp3    só para testar

A duração vem de `<clipe>/producao/linha.json` (total). Depois rode `python producao/mixar.py` no clipe como sempre.
Como: toca a intro, repete o miolo com crossfade de 4 s (o mesmo `music.loop_crossfade_seconds` do app) num ponto onde as batidas continuam o começo do miolo, e fecha com o
final natural da faixa (quando ela tem) ou com fade-out. As emendas ficam impressas, para você conferir de ouvido.
"""
from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import laco  # noqa: E402

CLIPES = Path(__file__).resolve().parents[1]
BIBLIOTECA = Path(__file__).resolve().parent / "biblioteca.json"
CROSSFADE_S = 4.0


def sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def carregar() -> list[dict]:
    return json.loads(BIBLIOTECA.read_text(encoding="utf-8"))["faixas"]


def sugerir(texto: str) -> None:
    if not carregar():
        print("A biblioteca ainda está vazia: gere a primeira trilha de um clipe (producao/gerar_musica.py) e rode clipes/_musica/catalogar.py.")
        return
    palavras = [p for p in sem_acento(texto).replace(",", " ").split() if len(p) > 2]
    pont = []
    for e in carregar():
        alvo = sem_acento(" ".join(e["tags"]) + " " + e["receita"] + " " + e["notas"])
        pont.append((sum(p in alvo for p in palavras), e))
    print(f'{"id":44s} {"dur":>6s} {"bpm":>4s}  pontos  tags')
    for n, e in sorted(pont, key=lambda t: (-t[0], t[1]["id"])):
        print(f'{e["id"]:44s} {e["duracao_s"]:5.0f}s {e["bpm_pedido"] or "-"!s:>4s}  {n:5d}   {", ".join(e["tags"][:5])}')


def estrutura(e: dict) -> dict:
    """Intro / miolo / final da faixa, a partir das partes do plano de geração."""
    partes = e.get("partes") or []
    dur = e["duracao_s"]
    if len(partes) >= 3:
        miolo = (partes[1]["ini"], partes[-2]["ini"] if len(partes) > 3 else partes[-1]["ini"])
        outro = next((p for p in partes if "outro" in p["rotulo"].lower()), None)
        fim_nat = next((p for p in partes if "end" in p["rotulo"].lower()), None)
        final_ini = (outro or fim_nat or {}).get("ini") if (outro or fim_nat) else None
        # miolo vai até o começo do trecho de fechamento (Outro) quando existir
        if outro:
            miolo = (partes[1]["ini"], outro["ini"])
        return {"intro_fim": partes[1]["ini"], "miolo": miolo, "final_ini": final_ini}
    return {"intro_fim": 0.0, "miolo": (0.0, dur - 0.5), "final_ini": None}  # trecho único: laço puro, fecha com fade


def montar(e: dict, duracao: float) -> tuple[object, dict]:
    x = laco.ler(CLIPES / e["arquivo"])
    est = estrutura(e)
    ini, fim = est["miolo"]
    c, corr = laco.ponto_de_laco(x, ini, fim, CROSSFADE_S)
    saida = laco.esticar(x, duracao, intro_fim=est["intro_fim"], laco=(ini, c), final_ini=est["final_ini"], f=CROSSFADE_S,
                         fade_final=0.8 if est["final_ini"] is not None else 2.5)
    tam_final = (len(x) / laco.SR - est["final_ini"]) if est["final_ini"] is not None else 0.0
    info = {"faixa": e["id"], "arquivo": e["arquivo"], "duracao_s": round(len(saida) / laco.SR, 2), "miolo": [round(ini, 1), round(c, 1)],
            "correlacao_da_emenda": round(corr, 3), "emendas_s": laco.emendas(duracao, (ini, c), CROSSFADE_S, tam_final),
            "final": "natural" if est["final_ini"] is not None else "fade-out", "crossfade_s": CROSSFADE_S}
    return saida, info


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sugerir")
    ap.add_argument("--faixa")
    ap.add_argument("--clipe")
    ap.add_argument("--duracao", type=float)
    ap.add_argument("--saida")
    ap.add_argument("--forcar", action="store_true")
    a = ap.parse_args()
    if a.sugerir:
        return sugerir(a.sugerir)
    if not a.faixa:
        ap.error("use --sugerir ou --faixa")
    e = next((f for f in carregar() if f["id"] == a.faixa), None)
    if not e:
        ap.error(f"faixa {a.faixa!r} não está na biblioteca (rode catalogar.py)")
    clipe = CLIPES / a.clipe if a.clipe else None
    duracao = a.duracao or json.loads((clipe / "producao" / "linha.json").read_text(encoding="utf-8"))["total"]
    destino = Path(a.saida) if a.saida else clipe / "assets" / "bgm.mp3"
    if destino.exists() and not a.forcar:
        raise SystemExit(f"{destino} já existe; use --forcar para trocar")
    saida, info = montar(e, duracao)
    laco.escrever(saida, destino)
    if clipe:
        (clipe / "producao" / "musica_biblioteca.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=1))
    print("gravado:", destino)


if __name__ == "__main__":
    main()
