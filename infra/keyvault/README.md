# Cofre de chaves (Azure Key Vault)

**Opcional.** Nada aqui roda sozinho: o app só consulta o cofre quando
`KSF_KEYVAULT_NAME` está definida, e sem ela continua lendo tudo do `.env`.

Por que: hoje as chaves da OpenAI, da ElevenLabs e a conexão de hospedagem do Instagram ficam em texto puro no
`fabrica/.env`. No cofre elas ficam criptografadas, com controle de quem lê e histórico de acesso.

## Passo a passo (uma vez)

1. **Criar o cofre** (confira antes com `what-if`; comandos no topo de `main.bicep`).
   `purgeProtection` vem ligada e não dá para desligar depois — se estiver só experimentando, passe `-p purgeProtection=false`.
2. **Enviar as chaves do `.env`:** `.\infra\keyvault\enviar-chaves.ps1 -Cofre kv-seu-cofre`
   (use `-SoMostrar` antes para ver a lista sem enviar nada).
3. **Ligar no computador:** acrescente `KSF_KEYVAULT_NAME=kv-seu-cofre` (o nome que você escolheu) ao `.env` e instale o extra:
   `pip install -e ".[keyvault]"`. Precisa de `az login` feito no computador (é o mesmo login que o app já usa para o Azure Blob).
4. **Conferir:** abra o app e rode uma geração de teste. Só depois de funcionar, **apague do `.env`** as quatro chaves migradas
   (`OPENAI_API_KEY`, `OPENAI_ADMIN_KEY`, `ELEVENLABS_API_KEY`, `AZURE_STAGING_CONNECTION_STRING`); o resto (caminhos, IDs públicos, flags) fica no `.env`.

## Como funciona

- `.env` e variáveis do sistema **sempre mandam**; o cofre só preenche o que faltar (`cofre.py`, `carregar_do_cofre`).
- Se o cofre estiver fora do ar ou sem permissão, o app avisa no log e segue com o que tiver — não trava.
- Segredos no cofre usam `-` no lugar de `_` (`OPENAI_API_KEY` → `OPENAI-API-KEY`).
- Os scripts dos clipes (`clipes/_comum/chaves.py`) usam o mesmo `cofre.py`.

## Quando uma chave vazar ou for trocada

Gere a chave nova no site do provedor, rode `enviar-chaves.ps1` de novo (ele cria uma nova versão do segredo) e revogue a antiga.
