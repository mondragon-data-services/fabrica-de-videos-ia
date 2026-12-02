"""Atalho: o código mora em clipes/_comum/linha.py (o mesmo para todos os clipes; corrija lá).

Uso: python producao/linha.py        (sem custo — só ffmpeg)
"""
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ.parent))
from _comum import linha  # noqa: E402

if __name__ == "__main__":
    linha.main(RAIZ)
