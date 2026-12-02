# Aulas técnicas

Toolkit de edição de vídeos técnicos (aulas, demos, tutoriais) **na sua marca**. O visual, o som e a estrutura são os
do [STYLE.md](STYLE.md) e valem para todas as aulas; cada aula só tem o seu `edit/lesson.json`.

Dois modos:

- **Aula gravada**: gravação de tela com câmera + apresentação (PDF/PPTX) → cortes pela fala, timelapse nas esperas,
  bolha da câmera, slides emoldurados, cartelas de capítulo, destaques, legenda SRT, capa, `youtube.json` e Reels.
- **Aula narrada** (sem gravação): material escrito → voz ElevenLabs + cenas animadas HyperFrames (texto, cards,
  listas, setas, terminal, código, ilustrações com rótulos) → o mesmo pacote final.

## Antes de começar

- **Python** 3.12+ com numpy, Pillow e requests (o ambiente da fábrica, `fabrica/.venv`, já tem tudo).
- **FFmpeg** no PATH (build completo, com libass) e **Node.js** 20+ (`npx hyperframes@0.8.94`, baixado sozinho).
- **Chave da ElevenLabs** (transcrição Scribe, voz da aula narrada, trilha da marca) no `.env` da fábrica
  (`fabrica/.env`) ou em `aulas-tecnicas/.env`, linha `ELEVENLABS_API_KEY=...`. O toolkit lê a chave sozinho:
  nunca cole a chave no chat nem num arquivo versionado.

## 1. Configure a sua marca (uma vez)

1. Edite [`brand/marca.json`](brand/marca.json):

   | Campo | O que é |
   |---|---|
   | `nome`, `slogan` | aparecem na vinheta, no cabeçalho dos slides, na tela final e no Reels |
   | `apresentador.nome`, `apresentador.cargo` | tarja do apresentador nas aulas gravadas (um lesson.json pode trocar em `presenter`) |
   | `cores` | `destaque`, `destaque_escuro`, `fundo`, `fundo_claro`, `fundo_escuro`, `painel`, `texto`, `texto_secundario`, `botao_inscrever`, `botao_curtir`, `botao_seguir` (hex) |
   | `fontes` | arquivos em `brand/fonts/` para `display`, `titulo`, `numero`, `texto`, `texto_medio`, `texto_seminegrito`, `texto_negrito`, `mono`, `mono_negrito` |
   | `redes.instagram`, `redes.youtube` | o @ que aparece no fim do Reels |
   | `convites` | textos do convite de abertura, da tela final e do Reels |
   | `chamada_servico.tela`, `chamada_servico.narrada` | linha opcional "faço vídeos assim para a sua empresa"; **vazio = desligado** |
   | `voz.id`, `voz.modelo` | voz da narração (ID da Voice Library da ElevenLabs) |

2. Troque `brand/logo_full.png` (1400×794), `brand/icon_gold.png` e `brand/icon_white.png` (1400×1196) pelos seus,
   com fundo transparente. Os que vêm no projeto são provisórios ("SUA MARCA").
3. Crie a assinatura sonora em `brand/audio/` (`bed.mp3`, `intro.mp3`, `whoosh.mp3`):
   `python aula.py marca-audio` (ElevenLabs Music + Sound Effects) ou `python aula.py marca-audio --sintetico` (sem chave,
   só para testar). Também pode salvar arquivos seus com esses nomes, desde que tenham licença para uso comercial.

## 2. Fluxo de uma aula gravada

As aulas ficam numa pasta por aula, por padrão em `aulas/<AAAA-MM-DD>_<tema>/` na raiz do repositório (fora do Git),
com a gravação e a apresentação. Os arquivos originais nunca são alterados: tudo vai para `<aula>/edit/`.

1. `python aula.py new <pasta>` → cria `edit/lesson.json` a partir de [`lesson.template.json`](lesson.template.json).
2. `python aula.py prepare <pasta>` → slides em `edit/deck/`, transcrição Scribe (`edit/transcripts/`), frases com tempo
   (`edit/takes_packed.md`), folhas de quadros (`edit/verify/sheets/`) e `edit/analysis.json` (canto da câmera ao longo
   do tempo, tela clara/escura, trocas de cena).
3. Preencha o `lesson.json` lendo essas evidências: `sections` (qual enquadramento em cada trecho), `layouts` (recortes;
   medir num quadro em resolução cheia), `broll`/`slides`, `drop` (regravações), `hook`, `chapters`, `markers`,
   `callouts`, `caption_fixes`, `thumbnail`, `youtube`. Confirme o plano com quem aprova o vídeo.
4. `python aula.py plan <pasta>` → confira duração, capítulos e timelapses.
5. `python aula.py all <pasta>` → gráficos HyperFrames + montagem + capa + `youtube.json` em `edit/publicar/`.
6. Reels/Shorts: bloco `reels` no lesson.json → `python aula.py reels <pasta>` → `edit/publicar/reels/` (reels.mp4,
   capa_reels.jpg, instagram.txt).
7. Controle de qualidade (STYLE.md §8). A publicação é sempre uma decisão humana: pelo app da fábrica ("🎓 Aulas
   técnicas") ou manualmente no YouTube.

## 3. Aula narrada (sem gravação)

Para material escrito (curso, roteiro): `lesson.json` com `"mode": "narrated"`, `chapters`, `scenes` (texto da narração +
elementos da tela) e `voice` — formato completo no cabeçalho de [`aula_video/narrated.py`](aula_video/narrated.py) e em
STYLE.md §9. Exemplo completo: [`examples/exemplo-aula-narrada.lesson.json`](examples/exemplo-aula-narrada.lesson.json).

1. `python aula.py voices <pasta>` → narração por cena (ElevenLabs, em cache) com o tempo de cada palavra; mostra o saldo
   de créditos antes de gastar.
2. `python aula.py preview <pasta> [cena ...]` → quadros de cada cena em `edit/scenes/<cena>/snapshots` (revisar o layout
   sem renderizar vídeo).
3. `python aula.py plan <pasta>` → programa com a duração de cada cena e capítulo.
4. `python aula.py all <pasta>` → peças da marca + cenas + montagem + capa + `youtube.json` (cenas e vozes em cache: refaz
   só o que mudou).

Elementos de cena: `text`, `card`, `panel`, `list`, `arrow`, `terminal`, `code` (aceita `lang: "sql"`), **`image`** (`src`
relativo a `edit/`, ex. `art/c1_mapa.jpg`; as imagens viajam com o projeto da cena e entram na assinatura de cache) e
**`pin`** (rótulo com ponto pulsante sobre a ilustração). Reels de aula narrada: `python aula.py reels <pasta>` (bloco
`reels` do lesson.json; STYLE.md §9).

## Estrutura

| Pasta/arquivo | O que é |
|---|---|
| `STYLE.md` | o padrão visual e sonoro (fonte da verdade) |
| `brand/` | **a sua marca**: `marca.json`, logo e ícone, fontes (licença OFL), bolha da câmera, `audio/` (trilha, vinheta, whoosh) |
| `graphics/<peça>/index.html` | templates HyperFrames: `intro`, `chapter`, `lowerthird`, `callout`, `cta`, `endcard`, `reels_cta`, `reels_end`, `scene` (cenas das aulas narradas); a pasta `assets/` de cada um é gerada de `brand/` |
| `aula_video/` | motor: `marca` (lê o marca.json), `edl` (cortes), `build` (montagem, áudio, legendas, final), `graphics`, `package`, `analyze`, `reels` (vertical), `narrated` e `narrated_reels` (aulas narradas), `audio_marca` |
| `aula.py` | linha de comando (`python aula.py` lista os comandos) |
| `lesson.template.json` | ponto de partida de cada aula |
| `examples/` | uma aula gravada e uma aula narrada completas (referência) |
| `tests/` | testes (`python -m pytest aulas-tecnicas/tests -q`, na raiz do repositório) |

Os trechos montados ficam em cache por conteúdo (`edit/parts/`): mudar um corte refaz só o que mudou. Mudar a marca
(marca.json ou logo) refaz as peças e cenas no próximo build.

## Custos

Tudo roda no seu computador, exceto a ElevenLabs: transcrição de uma aula gravada (Scribe, por minuto de áudio), voz de
uma aula narrada (por caractere) e, uma vez só, a trilha da marca (~2.000 créditos). Nada é gerado de novo sem `--force`.
