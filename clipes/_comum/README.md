# clipes/_comum — código compartilhado dos clipes

O código comum mora aqui e cada clipe tem só um **atalho** de poucas linhas em `producao/` (`narrar.py`, `linha.py`, `mixar.py`).
Assim, um erro corrigido aqui vale para todos os clipes.

| Módulo | O que faz | Custo |
|---|---|---|
| `narrar.py` | Voz por segmento na ElevenLabs, com tempos por palavra; nunca regera o que já existe; guarda o áudio original pago | **pago** |
| `linha.py` | Encadeia os segmentos numa linha do tempo e gera `assets/voz_total.wav` | grátis (ffmpeg) |
| `mixar.py` | Voz + trilha com ducking, alvo -14 LUFS → `assets/audio_mix.wav` | grátis (ffmpeg/numpy) |
| `chaves.py` | Lê `ELEVENLABS_API_KEY` etc.: ambiente > `fabrica/.env` > Key Vault (se ligado) | — |
| `verificar.py` | Tabela de conformidade dos clipes (README, fontes, atalho × cópia própria, renders locais) | — |
| `novo_clipe.py` | Cria um clipe novo a partir de `../_modelo/` | — |
| `video_ia.py` | Vídeo gerado por IA, plano a plano (`producao/plano_ia.json`): confere o plano, gera quadro inicial (gpt-image) e take (Gemini), segura o orçamento | **pago** (`conferir` é grátis) |
| `qualidade_video_ia.py` | Loop de qualidade do vídeo por IA: evidências, recortes, parecer, aprovação pela conta, limite de 3 rodadas (`.claude/skills/qualidade-video-ia/`) | grátis (ffmpeg) |

## Opções no `roteiro.json` (todas opcionais; sem elas valem os padrões)

```json
"linha": { "inicio": 0.3, "pausa": 0.16, "cauda": 1.6 },
"mix":   { "tp": -3.4, "alvo_trilha": -23.0, "duck": 7.0 }
```

`linha`: respiro (s) antes da 1ª fala, entre segmentos e depois da última. `mix`: pico real (dBTP) final, nível da trilha sem fala
(RMS dBFS) e quanto ela cai quando há fala.

## Quando um clipe precisa de cópia própria

Às vezes um vídeo precisa de uma variação real (duas versões com finais diferentes, sons de torcida, voz em outra língua no fim, só
trilha sem voz). Nesse caso o clipe pode ter a própria cópia de `narrar.py`/`linha.py`/`mixar.py`; `verificar.py` mostra quem tem.
Para voltar ao atalho: parametrize a diferença no `roteiro.json`, prove que a saída fica **idêntica byte a byte** e só então troque.
`gerar_musica.py` e `montar_video.py` ficam por clipe de propósito: o plano da trilha e as cenas são o conteúdo criativo de cada vídeo
(o `_modelo/` traz um ponto de partida para os dois).

## Corrigir ou melhorar um módulo

1. Edite aqui. O comando abaixo roda os testes (sem rede e sem gastar crédito), a partir da raiz do repositório:
   `fabrica/.venv/Scripts/python.exe -m pytest clipes/_comum` (no Linux/macOS: `fabrica/.venv/bin/python`).
2. Se a mudança alterar o som ou a linha do tempo, ela vale para todos os clipes **na próxima vez que forem refeitos**; os arquivos
   já gerados e publicados não mudam sozinhos.
3. Clipe novo: `python clipes/_comum/novo_clipe.py meu-clipe-2026`.
