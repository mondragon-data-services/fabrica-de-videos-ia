"""Atalho: o código mora em clipes/_comum/narrar.py (o mesmo para todos os clipes; corrija lá).

Uso: python producao/narrar.py [id ...]      (PAGO; nunca regera o que já existe — apague o mp3 e a entrada para refazer)
"""
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ.parent))
from _comum import narrar  # noqa: E402

if __name__ == "__main__":
    narrar.main(RAIZ)
