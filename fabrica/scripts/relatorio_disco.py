"""Relatório de onde está o espaço em disco da fábrica e dos clipes. SÓ LEITURA: não apaga nada.

Uso:  python scripts/relatorio_disco.py          (a partir da pasta fabrica/)

Por que não apaga: `output/stories/<ID>/` guarda imagens e vozes PAGAS (gpt-image, ElevenLabs) e `cache/` guarda gerações
reaproveitáveis por hash; apagar significa pagar de novo para refazer um vídeo. Decida com este relatório o que vale a pena guardar.
Os vídeos prontos não devem aparecer aqui: a regra do projeto é o vídeo morar no Azure (`cloud-sync`).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

FABRICA = Path(__file__).resolve().parents[1]
CLIPES = FABRICA.parent / "clipes"
VIDEO = {".mp4", ".mov", ".mkv", ".webm"}


def tamanho(pasta: Path) -> tuple[int, int, float]:
    """(bytes, nº de arquivos, mtime mais recente)."""
    total = n = 0
    recente = 0.0
    for p in pasta.rglob("*"):
        if p.is_file():
            st = p.stat()
            total += st.st_size
            n += 1
            recente = max(recente, st.st_mtime)
    return total, n, recente


def humano(b: float) -> str:
    for unidade in ("B", "KB", "MB", "GB"):
        if b < 1024 or unidade == "GB":
            return f"{b:.0f} {unidade}" if unidade == "B" else f"{b:.1f} {unidade}"
        b /= 1024
    return f"{b:.1f} GB"


def videos_em(pasta: Path) -> list[Path]:
    return [p for p in pasta.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO and "node_modules" not in p.parts]


def tabela(titulo: str, pastas: list[Path], limite: int = 12) -> None:
    linhas = []
    for p in pastas:
        total, n, recente = tamanho(p)
        idade = (time.time() - recente) / 86400 if recente else 0
        linhas.append((total, p.name, n, idade))
    linhas.sort(reverse=True)
    soma = sum(x[0] for x in linhas)
    print(f"\n{titulo}  —  {humano(soma)} em {len(linhas)} pasta(s)")
    for total, nome, n, idade in linhas[:limite]:
        print(f"  {humano(total):>9}  {nome:<42} {n:>5} arquivos  (mexido há {idade:.0f} dias)")
    if len(linhas) > limite:
        print(f"  … e mais {len(linhas) - limite} menores")


def main() -> int:
    print(f"Fábrica: {FABRICA}")
    for sub in ("output", "cache"):
        pasta = FABRICA / sub
        if pasta.is_dir():
            tabela(f"{sub}/ por subpasta", [p for p in pasta.iterdir() if p.is_dir()])
    historias = FABRICA / "output" / "stories"
    if historias.is_dir():
        tabela("output/stories/ por história", [p for p in historias.iterdir() if p.is_dir()], limite=15)

    perdidos = [p for base in (FABRICA / "output", CLIPES) if base.is_dir() for p in videos_em(base)]
    print(f"\nArquivos de vídeo neste computador (devem ir para o Azure com `cloud-sync`): {len(perdidos)}")
    for p in sorted(perdidos, key=lambda x: -x.stat().st_size)[:15]:
        print(f"  {humano(p.stat().st_size):>9}  {p.relative_to(FABRICA.parent)}")

    if CLIPES.is_dir():
        tabela("clipes/ por clipe", [p for p in CLIPES.iterdir() if p.is_dir() and not p.name.startswith("_")], limite=20)
    print("\n(Só leitura: nada foi apagado.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
