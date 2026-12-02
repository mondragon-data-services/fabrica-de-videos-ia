# Segurança

## Suas chaves ficam só no seu computador

- Todas as chaves (OpenAI, ElevenLabs, Google/YouTube, Instagram, Gemini, Azure) ficam em **`fabrica/.env`**.
  Os tokens de login (YouTube, Instagram) ficam em `secrets/`.
- O `.gitignore` não deixa esses arquivos entrarem no Git, e o `pre-commit` (gitleaks + bloqueio de arquivos de
  credencial) recusa o commit se alguém tentar. Instale-o uma vez: `pip install pre-commit && pre-commit install`.
- O `.claude/settings.json` proíbe o Claude Code de ler ou editar `.env` e `secrets/`. O código lê as chaves sozinho;
  nunca cole uma chave no chat.
- Use chaves com **limite de gasto** (OpenAI e ElevenLabs permitem) e, no Google Cloud, um projeto só para isto.

## Se uma chave vazar

1. **Revogue na hora** no painel do provedor e gere outra (apagar o commit não basta: a chave já foi vista).
2. Troque no `fabrica/.env`.
3. Confira o histórico de uso e de cobrança do provedor.

## O app é local

O app (Streamlit) escuta só em `localhost:8510` e não fica acessível na rede. Não o exponha na internet: ele não tem
login de usuários.

## Como relatar uma falha

Achou uma falha de segurança neste repositório? **Não abra uma issue pública.** Use o botão
"Report a vulnerability" na aba **Security** do repositório no GitHub (relato privado). Respondemos assim que possível.
