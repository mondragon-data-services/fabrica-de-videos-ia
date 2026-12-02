---
name: video-tecnico
description: Padrão para QUALQUER vídeo técnico do canal (aula, demo, tutorial, live editada, explicação de arquitetura/código/dados/IA) — gravado em tela ou narrado a partir de material escrito. Use sempre que pedirem para editar, montar, legendar, criar capa, capítulos, Reels/Shorts ou preparar a publicação de um vídeo técnico, ou quando houver uma gravação numa pasta de aula (aulas/<AAAA-MM-DD>_<tema>/). Aplica a identidade da marca (brand/marca.json: vinheta, cartelas de capítulo, bolha da câmera, slides emoldurados, timelapse com selo, trilha da marca, legenda SRT, capa) com o toolkit aulas-tecnicas/. Tem prioridade sobre escolhas de design genéricas das skills hyperframes/video-use para esses vídeos.
---

# /video-tecnico — vídeos técnicos na sua marca

Todo vídeo técnico do canal sai **igual**: o mesmo visual, a mesma estrutura e o mesmo som, definidos no toolkit
`aulas-tecnicas/`. Não proponha outro visual, outra fonte, outra música ou outra estrutura numa aula isolada; só mude
o padrão se pedirem uma mudança "para sempre" (ver o fim desta skill).

## Fontes da verdade (leia antes de editar)

- `aulas-tecnicas/STYLE.md`: o padrão (estrutura, cores, fontes, câmera, slides, cortes, áudio, legendas, capa,
  YouTube, Reels, controle de qualidade, aulas narradas).
- `aulas-tecnicas/README.md`: o fluxo e os comandos.
- `aulas-tecnicas/brand/marca.json`: nome, slogan, apresentador, cores, fontes, redes, convites, chamada do serviço
  (opcional), voz da narração.
- `aulas-tecnicas/examples/*.lesson.json`: uma aula gravada e uma aula narrada completas (copie a estrutura).

Caminhos relativos à raiz do repositório. Python: o ambiente da fábrica (`fabrica/.venv`; no Windows
`fabrica\.venv\Scripts\python.exe`). CLI: `python aulas-tecnicas/aula.py <comando> <pasta da aula>` (sem argumentos lista
os comandos).

## Antes da primeira aula

- Se `brand/marca.json` ainda está com "Sua Marca"/"Seu Nome", pergunte os dados da marca e preencha (ou avise que o
  vídeo sairá com o texto provisório). Logo e ícone: `brand/logo_full.png`, `brand/icon_gold.png`, `brand/icon_white.png`.
- Se faltar `brand/audio/bed.mp3`, `intro.mp3` ou `whoosh.mp3`, ofereça `aula.py marca-audio` (gasta créditos
  ElevenLabs: confirme antes) ou `aula.py marca-audio --sintetico` (grátis, só para testar).

## Fluxo de uma aula gravada (siga nesta ordem)

1. **Pasta**: uma por aula, por padrão `aulas/<AAAA-MM-DD>_<tema>/` na raiz do repositório (fora do Git), com a gravação
   e a apresentação. Nunca edite os arquivos originais: tudo vai para `<aula>/edit/`.
2. **`aula.py new`** e **`aula.py prepare`**: slides, transcrição Scribe (ElevenLabs, ~20 créditos/min), `takes_packed.md`,
   folhas de quadros, `analysis.json`.
3. **Entender a aula**: leia os slides (imagens), o `takes_packed.md` inteiro e as folhas de quadros. Meça os recortes
   num quadro em resolução cheia (conteúdo sem barra do navegador/favoritos/taskbar; onde está a câmera).
4. **Plano para quem pediu** (antes de montar): estrutura (gancho → vinheta → capítulos → tela final), o que sai
   (regravações, esperas), capítulos, destaques, duração estimada. Pergunte só o que o padrão não decide (padrão:
   manter as piadas e a ordem da gravação).
5. **`lesson.json`**: sections/layouts/broll/slides/drop/hook/chapters/markers/callouts/caption_fixes/thumbnail/
   youtube. Textos em português, com acentos; aspas curvas são OK (as variáveis vão por arquivo).
6. **`aula.py plan`** → **`aula.py all`** (gráficos HyperFrames, montagem, capa, `youtube.json`).
7. **Controle de qualidade** (STYLE.md §8) com quadros extraídos — o build já recusa trecho com contagem de quadros
   errada. Corrija e refaça; só então mostre.
8. **Publicação**: sempre decisão humana. Pelo app da fábrica (`fabrica/`, página "🎓 Aulas técnicas") ou manualmente.
   Você nunca publica. Nunca deixe `LINK_DO_GITHUB` na descrição.

## Regras que não mudam

- Marca: só a do `brand/marca.json` (cores, fontes, nome), ícone e logo de `aulas-tecnicas/brand/`. Fontes só com
  licença livre para uso comercial.
- Câmera: bolha raio 165 em (1745, 905) com anel; cobrir a bolha original; nunca sobre conteúdo.
- Slides: imagens originais emolduradas sobre o fundo da marca com o cabeçalho (ícone + nome + título).
- Trilha, vinheta e whoosh: sempre os de `brand/audio/` (assinatura sonora; não gerar música nova por aula; nunca música
  de terceiros sem licença).
- Master −14 LUFS; legenda SRT pt-BR como legenda do YouTube; capa 1280×720 no padrão da marca.
- **Convite no começo e no fim**: todo vídeo convida a curtir e se inscrever de forma amigável — card de abertura
  `cta_start` (automático, logo depois da tarja, sobre tela de app/IDE) + tela final. Textos em `convites` do marca.json.
- **Chamada do serviço**: opcional e desligada por padrão (`chamada_servico` vazio). Se estiver preenchida, aparece uma
  vez, no fim, em tom leve, sem preço nem urgência.
- Privacidade: nada de senha, e-mail, token, dado de cliente ou notificação pessoal na tela; recorte ou cubra.

## Aula narrada (sem gravação)

Quando o material é escrito (curso, roteiro) e não há gravação: `"mode": "narrated"` — voz ElevenLabs (`voz.id` do
marca.json ou `voice.id` do lesson.json) + cenas HyperFrames, mesma marca e mesmas peças fixas. Padrão em STYLE.md §9;
fluxo `aula.py voices → preview → all` no README. Regras: uma analogia só, saída de terminal/código sempre real
(capturada, nunca digitada), link do material real e público. O `youtube.json` declara a voz sintética à plataforma
(`contains_synthetic_media`); aviso na descrição só se quem pediu quiser.

## Reels / Shorts

Versão vertical de ~60 s de qualquer aula: escolha 5–7 falas fortes (gancho → problema → truque → prova → resumo),
confirme com quem pediu, escreva o bloco `reels` do lesson.json (clips com fronteiras de palavra, views/slides,
rótulos, capa e `instagram` com título, legenda e hashtags de nicho) e rode `aula.py reels`. Padrão em STYLE.md §7.
O mesmo arquivo vertical serve para Reels e Shorts.

## Quando o padrão precisa evoluir

Se pedirem uma mudança de estilo "para sempre", mude o **toolkit** (templates em `graphics/`, `brand/`,
`aula_video/`) e o `STYLE.md` — nunca só a aula atual —, rode `python -m pytest aulas-tecnicas/tests -q` e confira que os
exemplos continuam válidos (`aula.py plan`). Para trabalho longo de edição, delegue ao agente `editor-video-tecnico`.
