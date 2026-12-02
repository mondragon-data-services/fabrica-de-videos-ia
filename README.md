# Fábrica de Vídeos com IA

Kit completo para **criar, editar e publicar vídeos no YouTube e no Instagram com IA**: histórias infantis,
documentários, aulas técnicas, clipes e Reels/Shorts. Inclui um **app com botões** para quem não programa e um time de
**agentes e skills do Claude Code** que planeja, revisa e confere cada vídeo com você.

[![CI](https://github.com/mondragon-data-services/fabrica-de-videos-ia/actions/workflows/ci.yml/badge.svg)](https://github.com/mondragon-data-services/fabrica-de-videos-ia/actions/workflows/ci.yml)
![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue)
![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6)
![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB)

## O que dá para fazer

| Ferramenta | O que faz | Pasta |
|---|---|---|
| **Fábrica + app** | Planilha ou roteiro → texto → voz → imagens → vídeo → capa → YouTube. Histórias infantis e documentários narrados. O app (Streamlit) também envia vídeos prontos, posta Reels no Instagram, baixa vídeos do YouTube, mostra custos e guarda o acervo na nuvem (opcional). | [`fabrica/`](fabrica/) |
| **Aulas técnicas** | Gravação de tela + apresentação → aula editada no seu padrão visual: vinheta, capítulos, bolha da câmera, slides emoldurados, timelapse, legenda, capa, descrição e Reels. Também faz **aula narrada** a partir de material escrito, sem gravar. | [`aulas-tecnicas/`](aulas-tecnicas/) |
| **Clipes** | Vídeos curtos narrados ou musicais com cortes na batida, gráficos 2D/3D (HyperFrames, Three.js), checagem de fontes e **vídeo realista por IA** com controle de qualidade em até 3 rodadas. | [`clipes/`](clipes/) |
| **Agentes e skills** | Pesquisa de tendências, revisão de roteiro, controle de qualidade do vídeo pronto, inspeção de vídeo por IA, análise do YouTube, editor de aulas e mais. | [`.claude/`](.claude/) |

Tudo sai com a **sua marca** (nome, cores, logo, convites) e com o convite para curtir/seguir no começo e no fim.

> 📘 **Manual ilustrado:** baixe o projeto e abra o [`MANUAL.html`](MANUAL.html) com dois cliques. Ele mostra a instalação,
> a troca da marca, o primeiro vídeo e uma receita para cada tipo de vídeo, sem precisar saber programar.

## Começar em 4 passos (Windows 10/11)

1. **Baixe** o projeto:
   ```powershell
   git clone https://github.com/mondragon-data-services/fabrica-de-videos-ia.git
   cd fabrica-de-videos-ia
   ```
   (sem Git: botão verde **Code > Download ZIP** e extraia.)
2. **Instale**: botão direito em `instalar.ps1` > **Executar com o PowerShell**. Ele instala Python, FFmpeg e Node.js
   (pergunta antes), monta o ambiente, cria o arquivo de chaves e instala as skills do Claude Code.
3. **Coloque suas chaves** no `fabrica\.env` (o instalador abre o arquivo). Onde conseguir cada uma:
   [docs/contas-e-chaves.md](docs/contas-e-chaves.md). Sem chave nenhuma dá para testar com `KSF_USE_MOCKS=true`.
4. **Use**:
   - **App com botões**: dois cliques em `Abrir app.bat` → http://localhost:8510
   - **Com o Claude Code**: abra um terminal na pasta e digite `claude`. Depois peça em português, por exemplo:
     *"quais assuntos estão em alta para o meu canal?"*, *"edite a aula da pasta aulas\2026-12-01_meu-tema"*,
     *"crie um clipe de 60 s sobre…"*.

Passo a passo completo e ilustrado: **[MANUAL.html](MANUAL.html)** (abra no navegador). Versão em texto:
[docs/primeiros-passos.md](docs/primeiros-passos.md).

## Requisitos

- Windows 10 ou 11 (é onde tudo é testado; macOS/Linux podem funcionar com ajustes, mas não são testados)
- Python 3.14, FFmpeg (build completo), Node.js 20+, Git: o instalador cuida
- Contas nos serviços que você for usar (OpenAI, ElevenLabs, Google/YouTube, Meta/Instagram, Gemini, Azure): **cada
  uso é cobrado na sua conta**. A fábrica estima o custo antes e tem teto por vídeo.
- [Claude Code](https://claude.com/claude-code) para os agentes e skills (o app funciona sem ele)

## Agentes e skills do Claude Code

| Agente | Para quê |
|---|---|
| `pesquisador-de-tendencias` | Assuntos em alta (Google Trends + notícias) → pautas priorizadas |
| `revisor-de-roteiro` | Confere fatos, público, ritmo e convite **antes** de gastar voz e imagem |
| `editor-video-tecnico` | Monta aulas técnicas de ponta a ponta no seu padrão |
| `qa-video-final` | Controle de qualidade do vídeo pronto (quadros, áudio, legenda, convite, capa) |
| `inspetor-video-ia` | Procura alucinações em vídeo gerado por IA |
| `analista-youtube` | Lê o YouTube Analytics e diz o que repetir e o que mudar |
| `video-status` | Acompanha a produção de um vídeo na fábrica |

Skills do projeto: `video-tecnico`, `tendencias`, `qualidade-video-ia`, `prompt-de-imagem-seguro` e `novo-botao-no-app`.
O instalador acrescenta as skills de terceiros (HyperFrames, ElevenLabs, video-use).
Regras que a IA segue neste projeto: [CLAUDE.md](CLAUDE.md).

Fluxo de um vídeo novo: tendências → roteiro → `revisor-de-roteiro` → produção → (vídeo por IA: loop
`qualidade-video-ia`) → `qa-video-final` → **você** publica pelo app → `analista-youtube`.

## Segurança e uso responsável

- Chaves ficam só no seu computador (`fabrica\.env`, `secrets\`), fora do Git, e o Claude Code é proibido de lê-las.
  Ver [SECURITY.md](SECURITY.md).
- Nenhum agente publica sozinho: publicar é sempre decisão humana, e o primeiro envio vai como privado.
- Regras de conteúdo (crianças, IA, fontes, direitos autorais, LGPD): [docs/regras-de-conteudo.md](docs/regras-de-conteudo.md).

## Estrutura

```
fabrica/          app + pipeline (Python, pacote kids_story_factory), config/, docs/, tests/
aulas-tecnicas/   toolkit de aulas (aula.py), brand/marca.json, graphics/ (HyperFrames), STYLE.md
clipes/           _comum/ (narrar, mixar, verificar, vídeo por IA), _modelo/, _musica/
.claude/          agentes, skills e scripts do Claude Code; settings.json bloqueia .env e secrets/
infra/            Bicep opcional: acervo de vídeos no Azure e Key Vault
docs/             primeiros passos, contas e chaves, personalização, regras de conteúdo
MANUAL.html       manual ilustrado para quem vai usar (abra no navegador)
```

## Contribuir

Veja [CONTRIBUTING.md](CONTRIBUTING.md). Licença: [MIT](LICENSE); componentes de terceiros: [TERCEIROS.md](TERCEIROS.md).

Criado e mantido pela [Mondragon Data Services](https://github.com/mondragon-data-services).

---

### In English (short)

An end-to-end, AI-assisted video studio for YouTube and Instagram: kids stories, documentaries, technical lessons,
short clips and Reels/Shorts, with a no-code Streamlit app and a team of Claude Code agents and skills (trend research,
script review, final QA, AI-video hallucination inspection, analytics). Windows 10/11, Python 3.14, FFmpeg, Node.js.
Run `instalar.ps1`, put your API keys in `fabrica\.env`, then open `Abrir app.bat` or run `claude` in the folder.
Docs are in Brazilian Portuguese. MIT licensed.
