"""Cria a pasta de um clipe novo já no padrão do projeto, a partir de `clipes/_modelo/`.

Uso:  python clipes/_comum/novo_clipe.py meu-clipe-2026

Cria `clipes/meu-clipe-2026/` com README.md, fontes/VERIFICACAO.md, producao/roteiro.json e os atalhos narrar/linha/mixar
(que chamam `clipes/_comum`). Tudo que está marcado PREENCHER precisa ser trocado; `verificar.py --estrito` reclama enquanto restar.
Os scripts de trilha e de montagem (`gerar_musica.py`, `montar_video.py`) são específicos de cada vídeo: copie de um clipe parecido.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

CLIPES = Path(__file__).resolve().parents[1]
MODELO = CLIPES / "_modelo"


def criar(nome: str, base: Path = CLIPES) -> Path:
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", nome):
        raise SystemExit(f"nome inválido: {nome!r} (use minúsculas, números e hífen, ex.: como-fazer-cafe-2026)")
    destino = base / nome
    if destino.exists():
        raise SystemExit(f"{destino} já existe; não vou sobrescrever")
    shutil.copytree(MODELO, destino, ignore=shutil.ignore_patterns("__pycache__"))
    for pasta in ("assets", "renders"):
        (destino / pasta).mkdir()
    return destino


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    destino = criar(argv[0])
    print(f"criado: {destino}\nPróximo passo: trocar os PREENCHER (README, fontes/VERIFICACAO.md, producao/roteiro.json).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
