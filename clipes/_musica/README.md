# clipes/_musica — biblioteca de trilhas reaproveitáveis

**Reaproveite trilhas em assuntos parecidos** em vez de pagar uma trilha nova (Eleven Music) a cada vídeo. A trilha costuma ser o maior
gasto de um clipe: no plano `music_v2`, medimos cerca de **13,75 créditos por segundo** (≈ US$ 0,005/s na época; confira o preço atual
do seu plano). Oito vídeos com a mesma "receita" (explicativo de tecnologia, 104 bpm) custaram ≈ US$ 3,90; uma só trilha de 193 s
(≈ US$ 0,97) teria servido a todos.

A biblioteca começa **vazia** (`biblioteca.json` só traz o formato). Ela se enche sozinha à medida que você gera trilhas nos seus clipes
e roda `catalogar.py`.

| Arquivo | O que faz | Custo |
|---|---|---|
| `catalogar.py` | Lê as trilhas dos clipes (`<clipe>/assets/bgm*.mp3`) e grava `biblioteca.json`: duração, bpm, tom, receita, partes (intro/miolo/final), loudness, tags de assunto. Mantém as tags e notas escritas à mão | grátis |
| `montar_trilha.py` | `--sugerir "assunto"` lista as faixas parecidas; `--faixa ID --clipe PASTA` cria o `bgm.mp3` do clipe com a duração do `linha.json`, esticando a faixa (intro + miolo repetido com crossfade de 4 s + final natural ou fade) | grátis |
| `testar_trilhas.py` | Teste A/B num vídeo: monta a mesma mixagem (voz + trilha com ducking) com a trilha original e com faixas da biblioteca e grava `.m4a` para ouvir | grátis |
| `laco.py` | A parte técnica: andamento, ponto de emenda com batidas alinhadas, crossfade de potência igual | — |

## Como usar num vídeo novo

1. `python clipes/_musica/montar_trilha.py --sugerir "tutorial didático passo a passo"` (ou o assunto do vídeo).
2. Escolha a faixa e rode `python clipes/_musica/montar_trilha.py --faixa <id> --clipe <pasta-do-clipe>` depois de rodar `producao/linha.py` (precisa da duração).
3. `python producao/mixar.py` como sempre. **Ouça as emendas** (os instantes ficam em `<clipe>/producao/musica_biblioteca.json`).
4. Só gere trilha nova (`producao/gerar_musica.py`) quando nenhuma faixa servir. Ao gerar, prefira uma receita genérica e **registre-a**: `python clipes/_musica/catalogar.py`.

## Cuidados

- Vídeos da mesma série ficam com o mesmo "som" (identidade sonora do canal), o que é bom; para assuntos diferentes, use receitas diferentes.
- O catálogo aponta para os arquivos **onde estão** (nas pastas dos clipes): se apagar um `bgm.mp3`, a faixa some da biblioteca. Para uma faixa que vale guardar, copie para cá.
- Marque nas `notas` as faixas específicas demais (com letra, tema de um time, de uma data) para não usá-las em assuntos genéricos.
- **Licença:** use só trilha **original** (gerada por você ou com licença comercial clara). Confira os termos do seu plano do Eleven Music antes do uso comercial.
  Nunca use gravação de terceiros: no YouTube, um Short com mais de 1 minuto e reivindicação de direitos autorais pode ser bloqueado.
- O ponto de emenda é escolhido pelas batidas (correlação do envelope de ataques), não pela harmonia: ouvir as emendas continua sendo o controle de qualidade.
