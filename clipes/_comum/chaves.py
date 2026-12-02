"""Chaves de API dos scripts dos clipes: variável de ambiente > .env da fábrica > Key Vault (só se KSF_KEYVAULT_NAME existir).

Mesma ordem do app (o ambiente manda; ver fabrica/src/kids_story_factory/cofre.py).
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

RAIZ_REPO = Path(__file__).resolve().parents[2]
FABRICA = RAIZ_REPO / "fabrica"
ENV = FABRICA / ".env"


def _do_env(nome: str) -> str | None:
    if not ENV.exists():
        return None
    for linha in ENV.read_text(encoding="utf-8").splitlines():
        if linha.startswith(f"{nome}="):
            return linha.split("=", 1)[1].strip().strip('"')
    return None


def _do_cofre(nome: str) -> str | None:
    if not os.environ.get("KSF_KEYVAULT_NAME"):
        return None
    caminho = FABRICA / "src" / "kids_story_factory" / "cofre.py"
    spec = importlib.util.spec_from_file_location("ksf_cofre", caminho)
    if spec is None or spec.loader is None:
        return None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)  # só biblioteca padrão; o Azure é importado dentro, se o cofre estiver ligado
    modulo.carregar_do_cofre((nome,))
    return os.environ.get(nome)


def obter(nome: str) -> str:
    valor = os.environ.get(nome) or _do_env(nome) or _do_cofre(nome)
    if not valor:
        raise SystemExit(f"{nome} não encontrada (variável de ambiente, {ENV} ou Key Vault)")
    return valor
