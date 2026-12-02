"""Atalho: o código mora em clipes/_comum/mixar.py (o mesmo para todos os clipes; corrija lá).

Uso: python producao/mixar.py   (sem custo — só ffmpeg/numpy)
"""
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ.parent))
from _comum import mixar  # noqa: E402

if __name__ == "__main__":
    mixar.main(RAIZ)
