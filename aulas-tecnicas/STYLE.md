# Guia de estilo: vídeos técnicos na sua marca

**Regra:** todo vídeo técnico do canal (aula, demo, tutorial, live editada, explicação de arquitetura) usa este padrão.
Não se inventa outro visual, outra fonte, outra música ou outra estrutura numa aula isolada: mudar o estilo é mudar o
toolkit (e este arquivo), e então todas as aulas seguintes saem iguais. O código deste toolkit implementa tudo abaixo.

**A marca fica num lugar só**: [`brand/marca.json`](brand/marca.json) (nome, slogan, apresentador, cores, fontes, redes,
textos dos convites, chamada do serviço opcional, voz da narração) + `brand/logo_full.png`, `brand/icon_gold.png`,
`brand/icon_white.png` (troque pelos seus, nos mesmos tamanhos) + `brand/audio/` (trilha, vinheta, whoosh). Os
exemplos completos estão em [`examples/`](examples/): uma aula gravada e uma aula narrada.

## 1. Estrutura do vídeo

| Ordem | Peça | Duração | Detalhe |
|---|---|---|---|
| 1 | **Gancho** | 10–20 s | o momento mais forte da própria aula (resultado da demo, número surpreendente) + 1 destaque |
| 2 | **Vinheta da marca** | 6,4 s | ícone revelado, nome e slogan da marca, depois kicker + título + subtítulo da aula; impacto sonoro |
| 3 | **Cartela do Capítulo 1** | 3,6 s | "CAPÍTULO 1 DE N", número gigante na cor de destaque, título, subtítulo; whoosh |
| 4 | **Tarja do apresentador** | 7 s | 1 s depois da cartela: nome e cargo (`apresentador` no marca.json), canto inferior esquerdo, sobre área livre da tela |
| 5 | **Convite de abertura** | 7 s | card "CURTINDO A AULA? Deixa o like e se inscreve no canal…" com os botões INSCREVER-SE e CURTIR clicados; entra sozinho no primeiro momento de tela (app/IDE) depois da tarja, nos 3 primeiros minutos, nunca sobre slide (`cta_start.at` no lesson.json força outro instante) |
| 6 | **Aula** | — | cartelas "Capítulo N de M" nas viradas de assunto (3 a 6 capítulos) |
| 7 | **Tela final** | 14 s | "Obrigado por assistir!", botões INSCREVER-SE e CURTIR clicados, onde está o material, pergunta para os comentários, slogan; e, se você quiser, uma linha de chamada do serviço |

A ordem gravada pelo apresentador é respeitada (não reordenar a aula sem pedido).

**Convite no começo e no fim (padrão ligado):** o convite para curtir e se inscrever é sempre amigável e leve ("ajuda
muito a gente a trazer mais aulas"), nunca insistente nem com falsa urgência. Nas aulas: card de abertura (linha 5) +
tela final (linha 7). Os textos ficam em `convites` no marca.json; um lesson.json pode trocá-los para uma aula
(`cta_start`, `endcard`).

**Chamada do serviço (opcional, desligada por padrão):** se o canal também vende um serviço, a tela final pode trazer
uma linha escrita (`chamada_servico.tela`) e a aula narrada pode terminar com uma frase falada
(`chamada_servico.narrada`, acrescentada à cena `outro` quando o texto ainda não fala disso; `"service_cta"` no
lesson.json troca o texto de uma aula e `""` desliga). Vazio = não aparece. Mesmo tom do convite: leve, sem preço, sem
urgência, uma vez só.

## 2. Identidade visual

- **Cores** (`cores` no marca.json; o padrão é navy + dourado): `fundo` (`#1C2437`), `fundo_escuro`/`painel`
  (`#0F141F`/`#121826`, degradês e painéis), `destaque` (`#E3B964`, kickers e destaques), `destaque_escuro`
  (`#D9AE55`, número da cartela), `texto_secundario` (`#C5CDE0`), branco para títulos. `botao_inscrever` (vermelho)
  só na pílula da capa e no botão Inscrever-se; `botao_curtir` (azul) só no botão Curtir; `botao_seguir` no Reels.
- **Fontes** (em `brand/fonts`, todas com licença livre SIL OFL, ver `brand/fonts/OFL.txt`): *Barlow Condensed*
  Black para o nome da marca e números, ExtraBold para títulos; *Barlow* para texto corrido, subtítulos e legendas dos
  cards; *JetBrains Mono* para código e terminal. Para trocar, coloque o arquivo `.ttf`/`.otf`/`.woff2` (com licença que
  permita uso comercial) em `brand/fonts/` e aponte em `fontes` no marca.json.
- **Logo**: ícone (`brand/icon_gold.png`, 1400×1196) e logo completo (`brand/logo_full.png`, 1400×794, fundo
  transparente), sempre sobre o fundo escuro. Os que vêm no projeto são provisórios ("SUA MARCA").
- **Motivo visual**: rede de pontos e linhas bem sutil na vinheta; cards com cantos de 18–20 px e sombra suave; nada de
  listras decorativas nem cores fora da paleta.

Como funciona por dentro: cada peça HyperFrames (`graphics/<peça>/index.html`) não tem nome nem cor escritos; ela lê
`assets/brand.css` (fontes e variáveis `--brand-*`) e `assets/brand.js` (nome, slogan, @), que o toolkit gera do
marca.json a cada render (`aula_video/marca.py`). As pastas `graphics/*/assets/` são geradas e ficam fora do Git.

## 3. Tela, câmera e slides (1920×1080, 30 fps)

- **Recorte da área de conteúdo**: nunca mostrar barra do navegador, abas, favoritos, barra de tarefas nem
  notificações (privacidade e legibilidade). Zoom ≥ 1,19× em apps web, ~1,45× em IDE/notebook.
- **Bolha da câmera**: círculo de raio 165 px centrado em (1745, 905), anel com sombra (`brand/overlays/face_ring.png`,
  dourado; troque se mudar a cor de destaque), leve correção de pele (brilho/gama/saturação + nitidez). A bolha
  original da gravação é sempre coberta (recorte que a exclui ou remendo com a cor de fundo do app).
- **Slides**: sempre as imagens originais do deck, **emolduradas** (1536×864 em (48, 108), cantos 18 px, sombra) sobre o
  fundo da marca com o cabeçalho (ícone + nome + título da aula). A bolha fica fora do slide: nunca cobrir tabela, texto
  ou ilustração. Fala sobre tela parada (introdução, contexto) é ilustrada com o slide certo.

## 4. Ritmo e cortes

- Cortes na fronteira das palavras (transcrição ElevenLabs Scribe palavra a palavra); silêncios removidos (palavras a
  ≤ 0,55 s ficam juntas; margens de 0,10 s antes / 0,16 s depois).
- Sai: regravações, falsos começos, "ééé"/"hã" isolados, tosse/pigarro, erro técnico resolvido ao vivo (fica só o
  resultado). Piadas e comentários do apresentador **ficam** (são a voz do canal).
- Espera silenciosa ≥ 3 s em tela (query rodando, instalação) vira **timelapse** (gap/8, entre 1,4 e 4 s) com o selo
  "▶▶ ACELERADO N×" no topo central (gerado com as cores da marca em `brand/overlays/`).
- **Destaques de conceito** (card no canto superior esquerdo: kicker na cor de destaque em caixa alta, frase em Barlow
  Condensed, detalhe em Barlow; 5,5 s): ~1 a cada 2 minutos, nos conceitos-chave; não sobre slides (eles já explicam).

## 5. Áudio

- Voz: ruído de fundo removido por IA (DeepFilterNet, se instalado; sem ele, `afftdn` do FFmpeg), passa-alta 85 Hz,
  −2 dB em 220 Hz, +2,5 dB em 3,2 kHz, de-esser, compressor, nivelador.
- Trilha da marca (`brand/audio/bed.mp3`, lo-fi de estudo) em loop, baixa e com *sidechain* (some quando a voz entra),
  sobe na tela final. `intro.mp3` na vinheta, `whoosh.mp3` em cada cartela. É a assinatura sonora: não gerar outra
  música por aula. Gere uma vez com `python aula.py marca-audio` (ElevenLabs) ou `--sintetico` (sem chave, para testar),
  ou use arquivos seus com licença para uso comercial. Nunca use música de terceiros sem licença (o YouTube bloqueia).
- Master em **−14 LUFS**, pico ≤ −1 dBTP.

## 6. Legendas, capa e YouTube

- **Legenda**: SRT pt-BR, ≤ 42 caracteres por linha, 2 linhas, termos técnicos com a grafia certa (`caption_fixes`),
  enviada como legenda do YouTube — não queimada no vídeo.
- **Capa** 1280×720: esquerda no fundo da marca com kicker na cor de destaque, título branco enorme em 2 linhas, pílula
  vermelha com o gancho, logo da marca embaixo; direita a ilustração do deck (sem texto do slide) entrando em degradê.
- **YouTube** (`publicar/youtube.json`): título ≤ 100 caracteres com o termo de busca principal; descrição = abertura +
  "Nesta aula:" em tópicos + link do material + ferramentas; capítulos automáticos (primeiro em 00:00, ≥ 10 s cada);
  categoria Ciência e tecnologia; não é conteúdo infantil. Nunca publicar com `LINK_DO_GITHUB` na descrição.

## 7. Reels / Shorts (vertical 1080×1920, até ~60 s): `aula.py reels`

- Feito a partir da aula (bloco `reels` do lesson.json): gancho com o resultado mais forte (2–3 falas) → o problema → o
  truque → prova (número/benchmark) → resumo → tela final. Frases inteiras, cortadas nas fronteiras das palavras.
- Área segura do Instagram: tudo que importa entre y≈250 e y≈1550 (embaixo ficam legenda e nome; à direita os botões).
- Layout: cabeçalho da marca (ícone + nome + título curto) → rótulo da parte (O PROBLEMA, O TRUQUE…) sobre o canto do
  painel → painel 1000 px com o recorte do app ou o slide original → **legenda queimada palavra a palavra** (Barlow
  Condensed ExtraBold caixa alta, palavra falada na cor de destaque, sem aspas; Reels é assistido sem som) → bolha.
- Convite para seguir: card sobre o cabeçalho logo depois do gancho (`convites.reels_inicio`, com SEGUIR clicado) + tela
  final (`convites.reels_fim_titulo`, o @ de `redes.instagram`, SEGUIR/CURTIR/SALVAR e `convites.reels_fim_detalhe`).
- Áudio: mesma cadeia de voz, trilha um pouco mais presente (0,30) com sidechain, whoosh na troca de parte, −14 LUFS.
- Capa 1080×1920 com o texto na faixa central 1080×1350 (o que a grade do perfil mostra) e `instagram.txt` com título,
  legenda (gancho na 1ª linha, tópicos, pergunta para comentários, salvar/compartilhar, seguir, link na bio) e
  hashtags de nicho relevantes (não genéricas como #viral/#fyp).
- O mesmo arquivo vertical (1080×1920, H.264 + AAC 48 kHz, até 3 min) serve para Reels e Shorts.

## 8. Controle de qualidade (antes de mostrar a quem aprova)

1. Plano (`aula.py plan`): duração, capítulos e timelapses fazem sentido.
2. Contagem de quadros de cada trecho confere com o plano (o build recusa continuar se não conferir).
3. Quadros em cada cartela, destaque, tarja, timelapse e a cada 30 s: nada cobre conteúdo, nada de privacidade
   aparece (senha, e-mail, dado de cliente), textos cabem nos cards, slides inteiros.
4. Loudness por trecho (voz ≈ −14/−16 LUFS) e do master.
5. Legendas: termos técnicos corretos; `youtube.json` válido.
6. Convite no começo e no fim presentes (card de abertura e tela final).

## 9. Aulas narradas (sem gravação): `"mode": "narrated"` no lesson.json

Para conteúdo que não foi gravado em tela (curso escrito, roteiro, material de estudo). Mesma marca, mesma trilha,
mesmas peças fixas (vinheta, cartelas, convite de abertura, tela final); muda só a fonte da imagem e da voz. Exemplo
completo: [`examples/exemplo-aula-narrada.lesson.json`](examples/exemplo-aula-narrada.lesson.json) (Docker para times de
dados: usa `text`, `card`, `panel`, `list`, `arrow`, `terminal` e `code`).

- **Estrutura**: gancho narrado (cena `hook`) → vinheta → cartela do capítulo 1 → cenas do capítulo → … → tela final com
  a narração de fechamento (cena `outro`, 14 s ou mais). O convite de abertura (`cta_start`) entra 1 s depois do início da
  1ª cena do capítulo 1: **essa cena deixa livre o canto inferior esquerdo** (x 70–1130, y 760–980). Sem tarja do
  apresentador, sem bolha da câmera, sem timelapse.
- **Roteiro didático**: uma ideia grande por aula e **uma analogia só** usada do começo ao fim; do problema concreto para
  o nome técnico; blocos curtos (15–35 s); prever → rodar → interpretar nas demos; quiz com pausa e resposta; exercícios
  no fim. Números por extenso ("quarenta e quatro"), versões e siglas com pronúncia em `voice.pronounce` (troca só a
  fala, a legenda mantém o texto original).
- **Voz**: ElevenLabs (`voz.id` no marca.json vale para todas as aulas; `voice.id` no lesson.json troca para uma aula;
  modelo padrão `eleven_v3`), uma requisição por cena (cache por texto), com o tempo de cada palavra
  (`/with-timestamps`): as legendas SRT e os elementos da tela nascem desses tempos. Sem DeepFilterNet (voz sintética já
  é limpa): só passa-alta, compressor leve e nivelador; master −14 LUFS. O comando `voices` mostra o saldo de créditos
  antes de gastar.
- **Cenas** (`graphics/scene`, HyperFrames): tipos `text`, `card`, `panel`, `list`, `arrow`, `terminal`, `code` (com
  trechos destacados e notas; `lang: "sql"` disponível), `image` e `pin`. Cada elemento aparece quando a narração diz
  certa frase: `"at": "~frase dita"` (aceita `+0.4`/`-0.2`). Chip do capítulo (nome + pontos) no canto superior direito;
  cabeçalho da marca como nos slides. Texto com no mínimo 34 px; código/terminal 28–34 px; nada de texto cortado
  (conferir nos quadros com `aula.py preview`).
- **Honestidade técnica**: terminal e código mostram **execuções e arquivos reais** (capture com um script, nunca digite a
  saída); resumos de saída longa levam "…" e o tempo medido de verdade. Não inventar número, versão ou saída.
- **Transparência**: o `youtube.json` de aula narrada já marca `contains_synthetic_media` (declaração à plataforma de que
  a voz é sintética). Se você quiser também um aviso na descrição, escreva na própria descrição; o toolkit não acrescenta
  nada sozinho. Link do material = repositório real e público (nunca `LINK_DO_GITHUB`).
- **Capa**: mesma capa da marca; a arte da direita é uma imagem feita para a aula (`thumbnail.art_image` + `art_crop`),
  por exemplo um quadro da própria engine de cenas.
- **Aula ilustrada** (opcional): cada cena leva uma ilustração (`image`, em `edit/art/<id>.jpg`, 3:2, moldura na cor de
  destaque, zoom lento de 2,5%) e rótulos que apontam para pontos dela (`pin`: `x,y` do ponto, `side` = r|l|u|d, `dist`,
  `text`; o motor desenha ponto, pulso, linha e etiqueta no instante da fala). Se as ilustrações forem geradas por IA:
  gere primeiro uma **folha de personagens** e use-a como referência em todas as cenas, nomeando só os personagens da
  cena; **sem texto nas imagens** (rótulos são do motor); um estilo único; olhe **cada** imagem antes de montar; nunca
  regere arquivo existente (imagem custa). Ilustração à esquerda (60,125,1140×760) e cartões à direita (x 1230, 630 de
  largura), ou ilustração à direita na 1ª cena do capítulo 1 (o canto inferior esquerdo fica livre para o `cta_start`).
- **Reels/Shorts de aula narrada** (`aula.py reels`, `aula_video/narrated_reels.py`): bloco `reels` com `parts` (id, label,
  image, focus, card, text, hook). Mesmo layout do §7, mas o painel é a ilustração da aula (zoom lento), o cartão de
  termo-chave ocupa o lugar da bolha e a voz lê um roteiro curto próprio (uma requisição por parte, em
  `edit/voice_reels/`). Convite para seguir após o gancho e tela final como no §7; ~60–75 s. A fonte Barlow não tem setas
  (→): use palavras nos cartões.
- Comandos: `aula.py voices` → `aula.py preview` (quadros por cena, barato) → `aula.py all`. Detalhes no README.
