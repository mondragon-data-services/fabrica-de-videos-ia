"""Confere se cada pasta de clipe segue o padrão do projeto e mostra quem usa o código comum.

Uso:  python clipes/_comum/verificar.py             (mostra a tabela)
      python clipes/_comum/verificar.py --estrito   (sai com erro se faltar README ou fontes: serve para CI)

Obrigatório em todo clipe: README.md e `fontes/VERIFICACAO.md` (ou `fontes/MOMENTOS.md`, no caso dos recortes de debate).
Informativo: se linha/mixar/narrar são atalhos para `_comum` ou cópia própria; se há .mp4 de render guardado no computador
(o render final deve ir para o Azure com `cloud-sync`, ver CLAUDE.md).
"""
from __future__ import annotations

import sys
from pathlib import Path

CLIPES = Path(__file__).resolve().parents[1]
MODULOS = ("linha", "mixar", "narrar")
FONTES_ACEITAS = ("VERIFICACAO.md", "MOMENTOS.md")


def estado_do_script(clipe: Path, nome: str) -> str:
    arq = clipe / "producao" / f"{nome}.py"
    if not arq.exists():
        return "-"
    return "atalho" if arq.read_text(encoding="utf-8").startswith('"""Atalho:') else "PRÓPRIA"


def tem_preencher(clipe: Path) -> bool:
    """Sobrou algum PREENCHER (marca do `_modelo`) nos arquivos obrigatórios?"""
    alvos = [clipe / "README.md", clipe / "producao" / "roteiro.json", *(clipe / "fontes" / f for f in FONTES_ACEITAS)]
    return any(a.exists() and "PREENCHER" in a.read_text(encoding="utf-8") for a in alvos)


def analisar(clipe: Path) -> dict:
    fontes = clipe / "fontes"
    return {
        "clipe": clipe.name,
        "readme": (clipe / "README.md").exists() and not tem_preencher(clipe),
        "preencher": tem_preencher(clipe),
        "fontes": any((fontes / f).exists() for f in FONTES_ACEITAS),
        "scripts": {m: estado_do_script(clipe, m) for m in MODULOS},
        # renders na raiz do clipe e um nível abaixo (ex.: <clipe>/youtube/renders), as mesmas pastas que o cloud-sync varre
        "renders": len(list(clipe.glob("renders/*.mp4"))) + len(list(clipe.glob("*/renders/*.mp4"))),
    }


def clipes() -> list[Path]:
    return sorted(p for p in CLIPES.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def main(argv: list[str]) -> int:
    linhas = [analisar(c) for c in clipes()]
    print(f"{'clipe':40s} {'README':7s} {'fontes':7s} {'linha':8s} {'mixar':8s} {'narrar':8s} renders locais")
    for a in linhas:
        s = a["scripts"]
        readme = "ok"
        if not a["readme"]:
            readme = "PREENCH." if a["preencher"] else "FALTA"
        print(f"{a['clipe']:40s} {readme:7s} {'ok' if a['fontes'] else 'FALTA':7s} "
              f"{s['linha']:8s} {s['mixar']:8s} {s['narrar']:8s} {a['renders'] or '-'}")
    faltando = [a["clipe"] for a in linhas if not (a["readme"] and a["fontes"])]
    proprias = sum(1 for a in linhas for v in a["scripts"].values() if v == "PRÓPRIA")
    print(f"\n{len(linhas)} clipes; {len(faltando)} incompletos; {proprias} scripts com cópia própria (variações reais, ver _comum/README.md).")
    if faltando:
        print("Incompletos:", ", ".join(faltando))
    return 1 if ("--estrito" in argv and faltando) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
