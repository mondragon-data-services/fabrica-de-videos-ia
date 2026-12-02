# Primeiros passos

Do zero ao primeiro vídeo. Tempo: ~30 min de instalação + o tempo de criar as contas.

> Prefere com figuras? Abra o [`MANUAL.html`](../MANUAL.html) da raiz no navegador: é o mesmo caminho, ilustrado.

## 1. Instalar

1. Baixe o projeto (`git clone https://github.com/mondragon-data-services/fabrica-de-videos-ia.git` ou **Download ZIP**).
2. Botão direito em `instalar.ps1` > **Executar com o PowerShell**. Responda "S" ao que quiser instalar.
   - Se o Windows bloquear o script: abra o PowerShell na pasta e rode
     `powershell -ExecutionPolicy Bypass -File .\instalar.ps1`.
3. No fim ele roda `kids_story_factory validate`. Vermelho em uma chave = falta colocar no `.env` (próximo passo).

Instalação manual (sem o script): Python 3.14, FFmpeg *full* e Node.js 20+ no PATH; depois, dentro de `fabrica/`:

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.lock
.venv\Scripts\python.exe -m pip install -e . --no-deps
copy .env.example .env
.venv\Scripts\python.exe -m kids_story_factory init
npx skills add heygen-com/hyperframes -g -a claude-code -s '*' -y
npx skills add elevenlabs/skills -g -a claude-code -s text-to-speech speech-to-text music sound-effects setup-api-key -y
npx skills add browser-use/video-use -g -a claude-code -y
```

## 2. Chaves

Abra `fabrica\.env` no Bloco de Notas e cole as chaves. Onde conseguir cada uma: [contas-e-chaves.md](contas-e-chaves.md).
Para só conhecer o app sem gastar nada: `KSF_MODE=DEV` e `KSF_USE_MOCKS=true`.

Os modos do `.env`:

| `KSF_MODE` | O que acontece |
|---|---|
| `DEV` | nunca envia ao YouTube, processa poucos itens, parâmetros econômicos |
| `STAGING` | conteúdo real, envia só como **privado** |
| `PRODUCTION` | produção completa; publicar ainda exige confirmação no app |

## 3. Sua marca

Troque nome, cores, logo, redes e textos de convite: [personalizar.md](personalizar.md). Faça isso antes do primeiro
vídeo de verdade.

## 4. Primeiro vídeo

### Pelo app (sem programar)

1. Dois cliques em `Abrir app.bat` → http://localhost:8510.
2. **🔌 Conexões e ajuda**: deixe tudo verde (chaves, YouTube, FFmpeg).
3. Escolha o tipo de vídeo no menu: história infantil, documentário, vídeo avulso, aula técnica ou baixar do YouTube.
   O manual completo do app abre pelo próprio app (`fabrica/docs/manual-do-app.html`).

### Pelo Claude Code

Abra um terminal na pasta do projeto, digite `claude` e peça em português:

- *"Pesquise o que está em alta para um canal de culinária e me dê 5 pautas."* → `pesquisador-de-tendencias`
- *"Escreva o roteiro de um documentário de 8 minutos sobre a história do café e revise antes de narrar."* →
  roteiro em `fabrica/input/roteiros/` + `revisor-de-roteiro`
- *"Edite a aula da pasta aulas\2026-12-01_planilhas-dinamicas."* → skill `video-tecnico`
- *"Crie um clipe vertical de 60 s explicando juros compostos."* → `clipes/`
- *"Confira o vídeo pronto antes de eu publicar."* → `qa-video-final`

Antes de gastar créditos ou publicar, o Claude mostra o plano e o custo e espera o seu "ok".

## 5. Publicar

Sempre pelo app: o vídeo vai primeiro como **privado**; você confere no YouTube e só então clica em publicar.
Instagram: painel **📸 Instagram (Reels)** do vídeo ([fabrica/docs/instagram.md](../fabrica/docs/instagram.md)).

## Problemas comuns

| Sintoma | Solução |
|---|---|
| `ffmpeg` não encontrado | instale o FFmpeg *full* (`winget install Gyan.FFmpeg`) e abra um terminal novo |
| App não abre / porta ocupada | outro programa usa a 8510: mude `port` em `fabrica/.streamlit/config.toml` |
| YouTube pede login toda semana | o app do Google está "em teste"; normal, é só conectar de novo |
| Imagem bloqueada pelo gerador (`moderation_blocked`) | skill `prompt-de-imagem-seguro` |
| Render das animações falha | `npx hyperframes@0.8.94 doctor` |
