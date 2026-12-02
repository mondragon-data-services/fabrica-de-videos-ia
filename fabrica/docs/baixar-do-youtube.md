# Baixar do YouTube

Página **⬇️ Baixar do YouTube** do aplicativo (http://localhost:8510): cola o link, escolhe a qualidade e guarda o vídeo
(ou só o som, em MP3) para usar depois. Baixe só o que você tem direito de usar (vídeo seu, licença livre ou autorização do dono).

## Como funciona

1. **Ver as opções** — o aplicativo consulta o vídeo (`downloads.fetch_info`, sem baixar nada) e lista as qualidades que
   ele tem, de 144p a 4K, com o tamanho aproximado de cada uma. A sugestão é a melhor até 1080p (`downloads.default_height`).
2. **Baixar** — vira uma tarefa na fila (`youtube_download`); o worker roda `youtube-download`, o mesmo comando do terminal.
3. **Nuvem** — como todo vídeo do aplicativo, ao fim da tarefa o arquivo vai para o Azure (`downloads/<YT001>/`), é relido e
   conferido (sha256) e **sai do disco**. MP3 é pequeno: sobe, mas fica no computador.
4. **Usar depois** — **Assistir aqui** toca direto da nuvem; **Salvar no meu computador** gera um link assinado (vale 2 horas)
   em que o navegador baixa direto do Azure, já com o nome do vídeo. Pelo terminal: `cloud-restore --download-id YT001`
   traz o arquivo de volta para `data/downloads/YT001/`.

Cada download é uma pasta em `data/downloads/` (`record.json` + `video.mp4` ou `audio.mp3` + `thumbnail.jpg`), fora do Git.

## Biblioteca e regras

- **yt-dlp** (o padrão da comunidade; pytube e youtube-dl não acompanham as mudanças do YouTube). O **FFmpeg** da fábrica
  junta imagem e som, que o YouTube entrega separados acima de 360p.
- **Node.js (ou Deno)** precisa estar instalado: o YouTube exige que o yt-dlp resolva um desafio em JavaScript; sem isso as
  qualidades altas ficam lentas ou somem. A página "Conexões e ajuda" avisa se faltar.
- **Formato:** MP4 (H.264 + AAC) até 1080p, que toca em qualquer lugar. Acima de 1080p o YouTube só tem **AV1/VP9**: toca no
  navegador e no VLC, mas alguns editores não abrem (a tela avisa). Vídeo vertical (Short) é nomeado pelo lado menor: 1080×1920 = 1080p.
- **Só vídeo do YouTube, um por vez.** Link de outro site, de lista ou de canal é recusado antes de chegar ao yt-dlp.
- **Recusa** transmissão ao vivo e vídeo mais longo que `downloads.max_minutes` (4 h).
- **Mesmo vídeo, mesma qualidade** não baixa duas vezes.
- A tela lembra: baixe só vídeo seu, de licença livre ou com autorização. A licença que o YouTube informa (ex.: Creative
  Commons) aparece no cartão. Estes vídeos **não** são do canal: a lei de curtir/inscrever e a chamada do serviço não se aplicam.

## Manutenção: o yt-dlp envelhece

O YouTube muda o tempo todo e uma cópia velha do yt-dlp deixa de funcionar. Sintoma: "Não deu para baixar este vídeo… quem cuida da instalação
precisa atualizar o programa de download" em vários vídeos. **Conexões e ajuda → Baixar vídeos do YouTube** fica vermelho quando a
versão tem mais de 90 dias. Para atualizar:

```bash
.venv/Scripts/python.exe -m pip install -U "yt-dlp[default]"
.venv/Scripts/python.exe -m pytest tests/unit/test_downloads.py tests/integration/test_downloads.py -q
.venv/Scripts/python.exe -m pip list --format=freeze   # copiar yt-dlp e yt-dlp-ejs para o requirements.lock
```

Um vídeo indisponível ou privado é problema do vídeo, não do programa.

## Linha de comando

```bash
.venv/Scripts/python.exe -m kids_story_factory youtube-info --url "https://www.youtube.com/watch?v=..."   # só mostra as qualidades
.venv/Scripts/python.exe -m kids_story_factory youtube-download --url "..." --height 1080                 # vídeo (MP4)
.venv/Scripts/python.exe -m kids_story_factory youtube-download --url "..." --audio-only                  # só o som (MP3)
.venv/Scripts/python.exe -m kids_story_factory cloud-sync --download-id YT001
.venv/Scripts/python.exe -m kids_story_factory cloud-restore --download-id YT001
```

`--height` é o número que o `youtube-info` mostra ao lado de cada qualidade. Sem `--height` vale `downloads.default_height`.

## Ainda não tem

- **Apagar** um download pela tela (nem da nuvem): exige apagar o blob de `downloads/<ID>/`; a exclusão reversível de 14 dias
  do Azure protege, mas o botão ainda não existe.
- Baixar lista inteira, legendas ou vídeo com restrição de idade (exigiria login do YouTube no yt-dlp).
