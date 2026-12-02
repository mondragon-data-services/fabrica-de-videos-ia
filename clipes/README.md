# clipes/ — clipes, Reels e Shorts (HyperFrames)

Vídeos curtos e médios feitos em código: motion 2D, 3D com Three.js, desenho técnico, narração por IA e trilha original, com cortes
no ritmo. **Um projeto por pasta** (`clipes/<nome>/`), cada um com o próprio `README.md`, `fontes/VERIFICACAO.md` e `producao/`.

| Pasta | O que é |
|---|---|
| [`_comum/`](_comum/README.md) | Código compartilhado: narrar (ElevenLabs), linha do tempo, mixagem, verificador, vídeo por IA e o loop de qualidade |
| [`_modelo/`](_modelo/README.md) | Molde de um clipe novo (README, fontes, roteiro, atalhos, trilha e montagem de partida) |
| [`_musica/`](_musica/README.md) | Biblioteca de trilhas reaproveitáveis (começa vazia e cresce com os seus clipes) |

## Fazer um clipe novo

```bash
# a partir da raiz do repositório, com o Python da fábrica (fabrica/.venv)
python clipes/_comum/novo_clipe.py como-fazer-cafe-2026
cd clipes/como-fazer-cafe-2026
# 1. troque todo PREENCHER (README.md, fontes/VERIFICACAO.md, producao/roteiro.json)
python producao/narrar.py        # PAGO: voz por segmento (só gera o que falta)
python producao/linha.py         # linha do tempo + voz inteira
python ../_musica/montar_trilha.py --sugerir "assunto"   # grátis, se a biblioteca já tiver uma trilha parecida
python producao/gerar_musica.py  # PAGO: trilha original, se nenhuma servir
python producao/mixar.py         # voz + trilha, -14 LUFS
python producao/montar_video.py  # index.html (o molde é simples: troque pelas suas cenas)
npm run check && npm run render -- -o renders/como-fazer-cafe-2026.mp4
```

Conferência de todos os clipes: `python clipes/_comum/verificar.py` (`--estrito` sai com erro se faltar README, fontes ou sobrar PREENCHER).
Depois do render, peça ao agente `qa-video-final` a conferência do vídeo pronto antes de publicar.

Para criar cenas mais ricas, abra o Claude Code na pasta do clipe e peça; as skills `hyperframes*` (veja a instalação no README da raiz) sabem
o formato. A *produção* de clipes ainda não tem botão no app da fábrica: é pelo terminal ou pelo Claude Code.

## Regras que valem para todo clipe

- **Só número com fonte lida.** Todo fato, data e número do vídeo vai para `fontes/VERIFICACAO.md` com o link e a data da leitura.
  O que não foi confirmado não é narrado. Peça ao agente `revisor-de-roteiro` uma revisão **antes** de gastar voz e imagem.
- **Convite** para curtir, seguir e se inscrever **no começo e no fim**, em tom amigável. Vertical de até 3 min: um arquivo só para
  Reels e Shorts, e o convite cita as duas plataformas ("curte, segue no Instagram e se inscreve no canal do YouTube").
- **Chamada do serviço** (opcional): se o projeto configurou uma, entra uma vez, no fim (narrada quando há narração, na tela e na
  legenda). **Nunca** em conteúdo infantil, de família ou eleitoral.
- **Conteúdo eleitoral:** equilíbrio entre os lados e checagem redobrada. No Brasil, conteúdo eleitoral feito ou alterado com IA
  precisa de **rótulo explícito** de IA (Res. TSE nº 23.610/2019, alterada pela 23.732/2024); outros países podem ter regra parecida.
- **Conteúdo de saúde:** só fonte primária lida (ministério, agência reguladora, artigo), tom neutro, e reconferir a situação no dia de postar.
- **Declaração de conteúdo sintético:** ao publicar vídeo realista gerado ou alterado por IA, marque o seletor de "conteúdo alterado/sintético"
  do YouTube e do Instagram. Avisos na tela ou na descrição são escolha de cada canal (e obrigatórios onde a lei exige, como acima).
- **Pessoas reais:** sem rosto nem nome de pessoa real em prompt de imagem ou vídeo gerado; marcas reais só com decisão consciente do responsável.
- **Zonas seguras** do Reels/Shorts: texto importante fora de ~210 px no topo e ~400 px embaixo (em 1080×1920).

## Licenças de mídia

- **Música:** só trilha original (gerada por você) ou com licença comercial clara. Nunca gravação de terceiros: no YouTube, um Short com
  mais de 1 minuto e reivindicação de direitos autorais pode ser bloqueado no mundo todo.
- **Imagens e vídeos de terceiros:** só com licença livre (ex.: Wikimedia Commons CC BY/CC BY-SA, com crédito na tela e na legenda) ou
  autorização escrita do dono. Transmissão de TV e foto de agência não entram. Registre cada item na tabela "Mídia" do `VERIFICACAO.md`.
- **Imagens geradas por IA:** veja a skill `prompt-de-imagem-seguro` (o que costuma ser bloqueado e como descrever sem bloquear).

## Vídeo realista gerado por IA

Também é um clipe, com `producao/plano_ia.json`. Todo vídeo gerado passa pelo loop da skill **`qualidade-video-ia`** com o agente
**`inspetor-video-ia`** (inspetor em instância nova, que só olha e descreve), em **no máximo 3 rodadas de correção**:

```bash
python clipes/_comum/video_ia.py conferir clipes/<nome>          # grátis: acha o que costuma dar errado antes de pagar
python clipes/_comum/video_ia.py gerar clipes/<nome> <plano> --confirmo           # PAGO
python clipes/_comum/qualidade_video_ia.py evidencias clipes/<nome> --video renders/<nome>.mp4
python clipes/_comum/qualidade_video_ia.py status clipes/<nome>
```

- **Orçamento:** sem `orcamento_usd` no `plano_ia.json` (aprovado pelo responsável do projeto), nada é gasto; `video_ia.py` confere antes de cada chamada paga.
- **Prova:** julgar em recorte na resolução nativa; grade de miniaturas não absolve um defeito.
- **Limite honesto:** aprovado no loop = nenhum defeito bloqueante nem grave encontrado. Uma pessoa assiste e decide; ninguém no loop ouve o som.
  Reprovado na 3ª rodada é reprovado: entrega-se a melhor versão com a lista do que sobrou.
- Chave: `GEMINI_API_KEY` no `fabrica/.env` (o modelo padrão está em `video_ia.py`; confira os modelos disponíveis na sua chave antes de planejar).
