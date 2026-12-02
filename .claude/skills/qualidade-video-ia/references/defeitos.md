# Defeitos de vídeo gerado por IA: o que procurar

As categorias temporais vêm do VBench (consistência do sujeito e do fundo, cintilação, suavidade do movimento, grau de movimento),
acrescidas do que mais erramos na prática: anatomia, contato entre objetos e física. Os exemplos são genéricos de propósito: os casos
reais ficam em `correcoes.md` e em `evals/`, que o inspetor não lê, para que ele possa ser medido contra eles sem ter visto o gabarito.

| Categoria | O que é | Exemplo genérico |
|---|---|---|
| `anatomia` | Membro impossível: articulação a mais ou a menos, comprimento errado, membro sem origem, dedos fundidos | Braço longo demais, sem ombro visível de onde sair |
| `interpenetracao` | Um sólido atravessa outro, ou o contato não é real | Parte do corpo passando por dentro de uma estrutura; objeto "segurado" que só passa atrás dos dedos |
| `objeto_fantasma` | Algo surge ou cresce sem causa | Pilha de material crescendo no canto do quadro; objeto parado no caminho do sujeito |
| `permanencia` | Algo some, ou muda de forma sem causa | Estampa que se rearranja; objeto que evapora quando alguém passa |
| `continuidade_no_plano` | O sujeito muda dentro do plano | Cor ou desenho da roupa mudando no meio do plano |
| `continuidade_entre_planos` | A bíblia quebra de um plano para o outro | Peça de roupa com outra cor no plano seguinte |
| `fisica` | Movimento sem peso ou sem causa | Sujeito quase parado com o ambiente em movimento; velocidade do fundo incoerente com o movimento das rodas ou das pernas |
| `texto_inventado` | Texto ilegível, trocado ou deformado; número errado | Palavra quase certa de relance; número incompleto |
| `geografia` | O lugar não é o pedido | Lugar conhecido trocado por outro parecido |
| `camera_corte` | Corte não pedido; câmera que salta; zoom além do pedido | Plano "único" com salto no meio |
| `luz_cor` | Cintilação, céu que clareia e escurece, sombra ou reflexo incoerente | Céu oscilando dentro de uma cena contínua |
| `intencao` | Não mostra o que o plano pedia, mesmo sem defeito técnico | O elemento central do pedido nunca aparece |
| `artefato` | Borrão, deformação, textura derretendo, cópia de rosto | Multidão com rostos derretidos em plano próximo |
| `som` | Medição fora do normal: buraco de som, volume estranho | Plano quase mudo |

## Onde o modelo mais erra, nesta ordem

1. **Mão em contato com objeto**, sobretudo quando a pessoa está dentro de outra coisa (veículo, roupa, estrutura).
2. Duas pessoas se tocando ou trocando um objeto.
3. Texto e números, inclusive os que "parecem certos" de relance.
4. Peças finas e repetidas: mastros, raios, cercas, dedos.
5. Fundo aberto e profundo: quanto mais cenário, mais invenção.
6. O que muda entre planos gerados em pedidos separados.

**Armadilha de medir só consistência**: vídeo quase parado pontua alto em consistência. Por isso há o alerta `estatico`.
