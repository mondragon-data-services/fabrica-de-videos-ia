# Personalizar: sua marca, seu canal, suas regras

O projeto vem com uma marca de exemplo ("Sua Marca", azul-marinho e dourado). Troque nestes lugares, de preferência
antes do primeiro vídeo de verdade. Todos são texto simples; o Claude Code pode fazer por você ("troque a marca para
…, cores …, logo em …").

## 1. Aulas técnicas: `aulas-tecnicas/brand/`

| Arquivo | O que trocar |
|---|---|
| `marca.json` | `nome`, `slogan`, `apresentador` (nome e cargo), `cores` (destaque, fundos, texto, botões), `fontes`, `redes` (@ do Instagram, nome do canal), `convites` (textos de curtir/seguir no começo e no fim, Reels), `chamada_servico` (`tela` e `narrada`; vazio = desligada) e `voz` (`id` de uma voz da sua ElevenLabs para aulas narradas) |
| `logo_full.png`, `icon_gold.png`, `icon_white.png` | seu logo (mesmo tamanho em pixels e fundo transparente) |
| `fonts/` | outras fontes, só com licença que permita embutir (ex.: Google Fonts/OFL); aponte em `marca.json > fontes` |
| `overlays/face_ring.png` | o anel da bolha da câmera é uma imagem: se mudar a cor de destaque, troque-a |
| `audio/` | vinheta e trilha da marca: `python aula.py marca-audio` (ver `audio/LEIA-ME.txt`) |

As animações leem a marca na hora do render (`brand.css`/`brand.js` gerados a partir do `marca.json`); mudou a
marca, as peças são refeitas sozinhas. Regras visuais completas: [aulas-tecnicas/STYLE.md](../aulas-tecnicas/STYLE.md).

## 2. Fábrica e app: `fabrica/config/settings.yaml`

Cada chave tem um comentário explicando. As que você provavelmente vai mudar:

| Chave | Padrão | O que é |
|---|---|---|
| `paths.input` | `input/stories.xlsx` | sua planilha de histórias e documentários (arquivo local ou link do Google Sheets; para o link, autorize uma vez com `sheets-auth`) |
| `app.operator_name` | `Equipe` | nome de quem opera o app (saudação e "aprovado por") |
| `app.standalone_footer` | convite de curtir/inscrever | rodapé da descrição dos vídeos avulsos |
| `app.service_cta`, `app.service_cta_screen` | vazio | chamada do seu serviço na descrição e na tela final (vazio = desligada) |
| `documentary.service_cta` | `{}` | a mesma chamada narrada no fim dos documentários, por idioma |
| `youtube.title_suffix`, `youtube.default_tags`, `youtube.playlist_id` | histórias para dormir | sufixo do título, tags e playlist das histórias infantis |
| `lessons.root` | `../aulas` | onde ficam as pastas das aulas técnicas |
| `lessons.default_tags`, `lessons.description_footer` | "Sua Marca" | tags e rodapé da descrição das aulas |
| `instagram.username` | vazio | @ do perfil (sem @); vazio = aceita o perfil do token se for um só |
| `instagram.caption_footer`, `instagram.service_footer` | convite / vazio | fim da legenda dos Reels |
| `cloud.provider`, `cloud.account_url` | `none` | acervo no Azure (opcional; ver `fabrica/docs/acervo-na-nuvem.md`) |
| `budget.max_story_cost_usd` | `8.00` | teto de gasto por vídeo |

Cores do app: `fabrica/.streamlit/config.toml` (`[theme]`). Estilos visuais e vozes das histórias:
`fabrica/config/styles.yaml` e a coluna de voz da planilha.

## 3. Pauta e nicho do canal

- `.claude/skills/tendencias/nichos.txt`: os nichos que o `pesquisador-de-tendencias` acompanha no Google Trends
  (um por linha).
- `CLAUDE.md` (raiz): acrescente uma seção **"Meu canal"** com o público, o tom e as linhas editoriais. Todos os
  agentes leem esse arquivo.

## 4. Regras da casa

As regras padrão (convite no começo e no fim, conteúdo infantil, IA, fontes, direitos) estão em
[regras-de-conteudo.md](regras-de-conteudo.md) e resumidas no `CLAUDE.md`. Mudou uma regra "para sempre"? Mude no
`CLAUDE.md` e no código/configuração, não só em um vídeo.
