# PREENCHER: título do Reels / vídeo

PREENCHER: uma frase com formato, duração e o assunto (ex.: "Reels vertical de 70 s sobre …").

- Legenda pronta: `instagram_legenda.txt` · No app: vídeo avulso PREENCHER (ID no app), onde e quando foi postado.
- Fatos e fontes lidas: `fontes/VERIFICACAO.md` (só entra fato com fonte lida, anotada com a data de leitura).

## Regras deste vídeo

- PREENCHER: o que este vídeo NUNCA pode fazer (ex.: "só imagens livres do Commons", "sem rosto", "equilíbrio entre os lados").
- PREENCHER: o que reconferir no dia de postar (preço, tabela, "mais de N mil", situação de vacina…).
- Convite para curtir, seguir e se inscrever no começo e no fim (vertical de até 3 min: um arquivo só para Reels e Shorts, citando as duas
  plataformas). Chamada do serviço no fim **só se o projeto configurou uma** — e nunca em conteúdo infantil, de família ou eleitoral.

## Como refazer

```
python producao/narrar.py          # voz — pago; só gera o que falta (atalho para clipes/_comum)
python producao/linha.py           # linha do tempo + assets/voz_total.wav (atalho)
python clipes/_musica/montar_trilha.py --sugerir "assunto"   # grátis: reaproveita uma trilha da biblioteca, se houver
python producao/gerar_musica.py    # trilha original (Eleven Music) — pago; recusa se assets/bgm.mp3 já existe
python producao/mixar.py           # assets/audio_mix.wav (-14 LUFS) (atalho)
python producao/montar_video.py    # index.html (ponto de partida simples: troque pelas suas cenas)
npm run check && npm run render -- -o renders/<nome>.mp4
```

Se o acervo na nuvem estiver ligado (`fabrica/docs/acervo-na-nuvem.md`), rode `cloud-sync` depois do render.

Opções do `roteiro.json` (todas opcionais) que o código comum entende: `"linha": {"inicio", "pausa", "cauda"}` e
`"mix": {"tp", "alvo_trilha", "duck"}`; veja `clipes/_comum/README.md`.
