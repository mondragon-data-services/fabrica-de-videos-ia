---
name: novo-botao-no-app
description: Passo a passo para levar uma função nova ao app do operador (Streamlit, porta 8510) da fábrica (`fabrica/`) — comando de linha de comando, ação na fila de tarefas, botão, textos em português simples, testes e manual. Use sempre que criar ou mudar uma função que o operador do app precise usar, ou quando algo existir só na linha de comando (por exemplo, a produção de clipes, pesquisa de tendências).
---

# /novo-botao-no-app — toda função nova precisa de botão

Quem opera o app (o "operador", que pode não ser programador) usa **só o app**. Uma função que só roda no terminal não existe para ele. O app nunca executa trabalho
pesado direto na tela: o botão põe uma tarefa na fila e o worker roda os mesmos comandos de linha de comando que
já são testados. Siga essa ordem — é a mesma de tudo o que já está lá.

Pasta: `fabrica/`. App em **http://localhost:8510** (`.streamlit/config.toml`). A porta fica fora da 8501 (padrão do
Streamlit) para não brigar com outros apps Streamlit da máquina: não mude sem motivo.

## 1. Comando de linha de comando — `src/kids_story_factory/main.py`

Crie `cmd_<nome>(settings, args) -> int` e registre o subcomando no parser, como os vizinhos (`cmd_generate`,
`cmd_standalone_upload`…). O comando tem de funcionar sozinho no terminal, devolver 0/≠0 e escrever no log uma
última linha de erro que faça sentido — o app mostra essa linha (`worker.last_error_line`).

## 2. Ação na fila — `src/kids_story_factory/app/jobs.py`

- Acrescente um `ActionDef("<chave>", "<rótulo do botão>", "<rótulo enquanto roda>")` em `ACTIONS`.
- Acrescente a chave em `build_steps`: uma lista de listas de argumentos (cada lista é uma chamada do comando do
  passo 1). Ações em várias etapas são várias listas, na ordem (ex.: `approve_upload` = aprovar → enviar → publicar).
- Tudo que publica ou torna algo público passa por uma etapa de **aprovação** antes. Instagram não tem modo
  privado: a aprovação é a única trava.

## 3. Quando o botão aparece — `src/kids_story_factory/app/services.py`

O estado amigável (`Friendly`) e a lista de ações disponíveis (`available_actions`, `standalone_actions`,
`instagram_actions`…) decidem o que a tela oferece. O botão só aparece quando a ação faz sentido naquele estado;
erro vira frase explicando o que fazer (`explain_error`), nunca código ou traceback.

## 4. Botão e tela — `app/ui.py` e `app/pages.py`

- Botão: use os auxiliares existentes (`action_button`, `standalone_button`, `instagram_button`), que chamam
  `ui.enqueue(data, "<chave>", story_id, **opções)` e mostram o aviso "Tarefa iniciada".
- Ação que gasta dinheiro, publica ou não tem volta abre um **diálogo de confirmação** (`produce_dialog`,
  `approve_dialog`, `publish_dialog`) dizendo o que vai acontecer e quanto custa.
- Página nova: função em `pages.py` + entrada em `PAGES` no `app/streamlit_app.py` (título e ícone em português).
- Textos: português simples, sem jargão ("Produzir vídeo", não "Run pipeline"). Histórias e documentários usam
  textos diferentes — veja `_say(data, texto_infantil, texto_documentario)`.
- Progresso aparece na página "Produção" (`watch_jobs`, `friendly_log`): inclua a tradução das linhas de log novas.

## 5. Testes

- `tests/unit/test_app_services.py`: `build_steps` da ação nova e em que estados ela aparece.
- Teste do comando no modo de simulação (`providers/mock.py`), sem gastar API.
- Rode: `.venv/Scripts/python.exe -m pytest tests/unit -q`.

## 6. Ver funcionando

Abra o app (`Abrir app.bat`, ou `.venv/Scripts/python.exe -m streamlit run
src/kids_story_factory/app/streamlit_app.py`) em http://localhost:8510, clique no botão novo e acompanhe a tarefa
até o fim na página "Produção". Teste também o caminho de erro: a mensagem tem de dizer o que o operador faz agora.

## 7. Documentar

- `docs/manual-do-app.html`: onde fica o botão e o que ele faz, com as mesmas palavras da tela.
- `CLAUDE.md` da raiz: tire o aviso "sem botão no app" do item que ganhou botão.

## Não esquecer

- Regra do canal: vídeo novo sai com o convite de curtir e se inscrever no começo e no fim (Reels: "seguir o perfil"); a chamada do
  serviço só entra se o projeto configurou uma (`app.service_cta` no `config/settings.yaml`).
- Custo e limite: se a função gasta voz ou imagem, mostre a estimativa antes (`_quota_line`, `estimates`).
- Nunca mostre nem registre chaves; conexões novas entram em "Conexões e ajuda" (`connection_checks`).
