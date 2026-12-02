# Componentes de terceiros e licenças

O código deste repositório é MIT ([LICENSE](LICENSE)). Os itens abaixo são de terceiros e seguem a licença de cada um.

## Incluídos no repositório

| Item | Onde | Licença |
|---|---|---|
| Fontes **Barlow** e **Barlow Condensed** (Jeremy Tribby) | `aulas-tecnicas/brand/fonts/` | SIL Open Font License 1.1 (`OFL.txt` ao lado das fontes) |
| Fonte **JetBrains Mono** | `aulas-tecnicas/brand/fonts/` | SIL Open Font License 1.1 (`JetBrainsMono-LICENSE-OFL.txt`) |
| **GSAP** (`gsap.min.js`, GreenSock/Webflow) | `aulas-tecnicas/brand/`, `fabrica/src/kids_story_factory/video/vendor/` | Licença padrão "no charge" da GSAP (uso gratuito, inclusive comercial): https://gsap.com/standard-license |
| Trilhas e efeitos **procedurais** da fábrica | gerados na sua máquina por `fabrica/src/kids_story_factory/audio/procedural.py` | obra original deste projeto (MIT) |
| Logotipos de exemplo ("Sua Marca") | `aulas-tecnicas/brand/` | criados para este projeto (MIT); troque pelos seus |

## Instalados pelo `instalar.ps1` (não estão no repositório)

| Item | Origem | Observação |
|---|---|---|
| Skills **HyperFrames** (`hyperframes`, `hyperframes-*`, `general-video`, `media-use`, `music-to-video`) e a CLI `hyperframes` | https://github.com/heygen-com/hyperframes | licença do projeto de origem |
| Skills **ElevenLabs** (`text-to-speech`, `speech-to-text`, `music`, `sound-effects`, `setup-api-key`) | https://github.com/elevenlabs/skills | licença do projeto de origem |
| Skill **video-use** | https://github.com/browser-use/video-use | MIT |
| Bibliotecas Python | `fabrica/requirements.lock` | licença de cada pacote (PyPI) |
| FFmpeg, Node.js, Python, Git | winget | licença de cada programa |

## Serviços pagos usados pelo código

OpenAI (texto e imagem), ElevenLabs (voz, música, efeitos, transcrição), Google Gemini (vídeo por IA, opcional),
YouTube Data API, Instagram Graph API e Azure Blob Storage (opcional). Cada um tem os próprios termos de uso; o que
você gera com eles segue esses termos. Ver [docs/contas-e-chaves.md](docs/contas-e-chaves.md).
