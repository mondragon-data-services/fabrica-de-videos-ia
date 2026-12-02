"""Chaves no Azure Key Vault, opcional e desligado por padrão.

Só age quando a variável de ambiente ``KSF_KEYVAULT_NAME`` existe (nome do cofre, sem ``.vault.azure.net``). Nesse caso,
cada chave da lista abaixo que ainda não esteja no ambiente é buscada no cofre e colocada em ``os.environ`` — ou seja,
``.env`` e variáveis do sistema continuam mandando, e o cofre só preenche o que faltar.

Só usa a biblioteca padrão; ``azure-identity`` e ``azure-keyvault-secrets`` são importados apenas se o cofre estiver
ligado (extra ``keyvault`` do pyproject). Um erro no cofre nunca derruba o programa: vira aviso e segue com o que há.
O Key Vault não aceita ``_`` em nomes de segredo, então ``OPENAI_API_KEY`` fica guardado como ``OPENAI-API-KEY``.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, Iterable

log = logging.getLogger(__name__)

NOME_DO_COFRE = "KSF_KEYVAULT_NAME"

# Só o que é segredo de verdade. Caminhos, IDs públicos e flags continuam no .env.
CHAVES_NO_COFRE = (
    "OPENAI_API_KEY",
    "OPENAI_ADMIN_KEY",
    "ELEVENLABS_API_KEY",
    "AZURE_STAGING_CONNECTION_STRING",
)


def nome_no_cofre(variavel: str) -> str:
    return variavel.replace("_", "-")


def _cliente_padrao(nome_do_cofre: str) -> Any:
    from azure.identity import DefaultAzureCredential  # type: ignore[import-not-found]
    from azure.keyvault.secrets import SecretClient  # type: ignore[import-not-found]

    return SecretClient(vault_url=f"https://{nome_do_cofre}.vault.azure.net", credential=DefaultAzureCredential())


def carregar_do_cofre(
    chaves: Iterable[str] = CHAVES_NO_COFRE,
    *,
    ambiente: dict[str, str] | None = None,
    criar_cliente: Callable[[str], Any] = _cliente_padrao,
) -> list[str]:
    """Preenche no ambiente as chaves que faltam. Devolve os nomes preenchidos (vazio se o cofre está desligado)."""
    env = os.environ if ambiente is None else ambiente
    cofre = (env.get(NOME_DO_COFRE) or "").strip()
    if not cofre:
        return []
    faltando = [c for c in chaves if not env.get(c)]
    if not faltando:
        return []
    try:
        cliente = criar_cliente(cofre)
    except Exception as erro:  # biblioteca ausente, sem login do Azure…
        log.warning("Key Vault '%s' indisponível (%s); seguindo só com .env e variáveis do sistema.", cofre, erro)
        return []
    preenchidas: list[str] = []
    for chave in faltando:
        try:
            valor = cliente.get_secret(nome_no_cofre(chave)).value
        except Exception as erro:  # segredo inexistente ou sem permissão
            log.warning("Chave %s não veio do Key Vault '%s': %s", chave, cofre, erro)
            continue
        if valor:
            env[chave] = valor
            preenchidas.append(chave)
    return preenchidas
