# Fábrica de Vídeos com IA: instruções para o Claude Code

Fale sempre em **português do Brasil**, com linguagem simples: quem usa este projeto não precisa ser programador.

## Projetos

- `fabrica/`: fábrica de histórias infantis e documentários (planilha `input/stories.xlsx` ou roteiro
  `input/roteiros/*.md` → vídeo → YouTube) e o **app** da pessoa que opera (Streamlit, http://localhost:8510,
  `Abrir app.bat`). Toda função nova precisa de **botão no app** (skill `novo-botao-no-app`). CLI:
  `fabrica\.venv\Scripts\python.exe -m kids_story_factory <comando>` (rode dentro de `fabrica/`). Configuração:
  `fabrica/config/settings.yaml`. Docs: `fabrica/docs/`.
- `aulas-tecnicas/`: toolkit dos vídeos técnicos (aulas gravadas e **narradas**). Sempre no padrão do
  `aulas-tecnicas/STYLE.md` e da marca em `aulas-tecnicas/brand/marca.json` (skill `video-tecnico`, agente
  `editor-video-tecnico`). Mudança de estilo "para sempre" = mudar o toolkit + STYLE.md, nunca só uma aula.
  As aulas ficam em `aulas/<AAAA-MM-DD>_<tema>/` (fora do Git); os originais nunca são alterados, a edição vai para
  `<aula>/edit/`.
- `clipes/`: clipes e Reels (HyperFrames: motion 2D, 3D com Three.js), **um projeto por pasta**. Clipe novo:
  `python clipes/_comum/novo_clipe.py <nome>`; conferência: `python clipes/_comum/verificar.py`. Só número com fonte
  lida (`fontes/VERIFICACAO.md`).

## Segurança (obrigatório)

- **Nunca** leia, mostre, copie ou peça para colar no chat o conteúdo de `.env` ou de `secrets/`. O código lê as
  chaves sozinho; para saber se estão configuradas: `python -m kids_story_factory validate` (dentro de `fabrica/`).
- Nunca faça commit de `.env`, `secrets/`, vídeo, áudio, fotos de pessoas reais ou material de terceiros sem licença.
- Operações que **gastam créditos** (imagem, voz, música, vídeo por IA) ou **publicam** (YouTube, Instagram): mostre o
  custo estimado e peça confirmação antes. Vídeo por IA não gasta sem `orcamento_usd` aprovado no `producao/plano_ia.json`.
- **Nenhum agente publica.** Publicar é sempre decisão humana, pelo app, primeiro como privado.

## Regras de conteúdo (detalhes em `docs/regras-de-conteudo.md`)

- **Convite no começo e no fim** de todo vídeo, amigável e sem insistência: documentário (botão após o gancho + botões
  no fim + convite narrado), história infantil (só frase visual **para os pais**, nunca narrada), aula técnica (card
  `cta_start` + tela final + rodapé da descrição), vídeo avulso (rodapé da descrição), Reels ("curte e segue").
- **Chamada do serviço**: opcional; só entra se o dono do projeto preencheu os textos na configuração. Nunca em
  conteúdo infantil, de família ou eleitoral.
- **IA**: declare "conteúdo sintético" na plataforma quando o vídeo mostrar algo realista que não aconteceu. Conteúdo
  eleitoral no Brasil exige rótulo explícito de IA (Res. TSE 23.610/2019, alterada pela 23.732/2024). Sem rosto nem
  nome de pessoa real em prompt.
- **Fatos**: só com fonte lida; saúde só com fonte primária; política com equilíbrio entre os lados.
- **Direitos**: trilha própria ou licenciada; imagem de terceiros só com licença livre (com crédito) ou autorização
  escrita.

## Um só arquivo para Reels e Shorts

Vídeo **vertical (9:16, 1080×1920) de até 3 min**: gera-se, confere-se (`qa-video-final`) e posta-se **um arquivo só**
nas duas plataformas (MP4 H.264 High 4:2:0 30 fps, AAC-LC 48 kHz estéreo, ≤ 300 MB, moov no início). O convite cita as
duas: "curte, segue no Instagram e se inscreve no canal do YouTube". Só legenda, descrição, hashtags e capa mudam por
plataforma. Mantenha texto importante fora da interface (~210 px no topo, ~400 px embaixo). Horizontal ou acima de
3 min: um arquivo por plataforma.

## Vídeo realista por IA: no máximo 3 rodadas de correção

Todo vídeo gerado por IA (Gemini e parecidos) passa pelo loop da skill **`qualidade-video-ia`** com o agente
**`inspetor-video-ia`** (sempre em instância nova, sem saber o prompt) até não ter alucinação, em no máximo 3 rodadas.
O código (`clipes/_comum/qualidade_video_ia.py`) aprova pela conta dos defeitos e guarda o melhor take. Grade de
miniaturas não absolve: julgue em recorte na resolução nativa. Reprovado na 3ª rodada: entregue a melhor versão com a
lista do que sobrou.

## Agentes e modelos

Cada agente fixa o próprio `model` e `effort` no frontmatter (IDs completos, não aliases):

| Agente | Modelo | Por quê |
|---|---|---|
| `editor-video-tecnico` | Opus | Aula longa: plano + build + controle de qualidade visual |
| `revisor-de-roteiro` | Opus | Confere fatos e público antes de gastar voz e imagem |
| `inspetor-video-ia` | Opus | Julgamento visual fino em recortes |
| `qa-video-final` | Sonnet | Lê quadros e medições do vídeo pronto |
| `pesquisador-de-tendencias` | Sonnet | Muita busca e leitura, síntese em pautas |
| `analista-youtube` | Sonnet | Lê o Analytics e recomenda |
| `video-status` | Haiku | Só leitura e resumo |

Fluxo: `pesquisador-de-tendencias` → roteiro → `revisor-de-roteiro` → produção → (vídeo por IA: `qualidade-video-ia`)
→ `qa-video-final` → publicação pelo app (humana) → `analista-youtube`.

Skills de terceiros (`hyperframes*`, `general-video`, `media-use`, `music-to-video`, `video-use`, ElevenLabs) são
instaladas pelo `instalar.ps1` no usuário; não edite o `SKILL.md` delas (a atualização desfaz).

## Engenharia

- Testes: `cd fabrica; python -m pytest -m "not slow and not paid"` (~15 s); `pytest aulas-tecnicas/tests`;
  `pytest clipes/_comum`. Lint: `ruff check fabrica/src fabrica/tests clipes/_comum`.
- Dependências: `fabrica/requirements.lock` = versões exatas testadas (Python 3.14); atualize de propósito e rode os testes.
- `pre-commit` bloqueia chave, arquivo de credencial e arquivo grande (> 2 MB).
