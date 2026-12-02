---
name: prompt-de-imagem-seguro
description: Regras para descrever personagens e cenas sem que o gerador de imagens (gpt-image) bloqueie a saída, e como diagnosticar um bloqueio. Use ao escrever ou revisar descrições de personagens, campos visuais da planilha, `Direção visual` de um roteiro, ou quando a produção falhar com `moderation_blocked` / `SAFETY_BLOCKED`.
---

# /prompt-de-imagem-seguro — imagens que não são barradas

O gerador barra em dois momentos: no **prompt** e na **imagem pronta**. O segundo é o traiçoeiro — o prompt passa,
a imagem é recusada e o erro vem como `moderation_blocked`, `moderation_stage: output`, `categories: ['other']`,
sem dizer o motivo.

## Bloqueios já conhecidos

| O que barrou | Por quê | Como descrever |
|---|---|---|
| Homem adulto de **barba + manto/túnica longa + cajado** (personagem de uma história medieval) | O conjunto é a iconografia de Cristo; o filtro barra semelhança com figura religiosa | Quebre o conjunto: cabelo curto, capuz, colete de couro, coroa ou elmo visível. Nunca os três juntos |
| Visões, milagres e aparições como **figura** | Mesmo motivo | Desenhe só como **luz** — clarão, raio, brilho no céu |

Ao achar um bloqueio novo, acrescente uma linha aqui com a data, o que barrou e a correção que funcionou.

## Regras gerais

- **Pessoa real**: sem rosto reconhecível nem nome no prompt. Use silhueta, costas, mãos, objeto ou cartaz ilustrado sem rosto.
- **Marcas e clubes**: sem escudo, logotipo ou uniforme oficial; use cores e ambiente.
- **Criança**: sempre vestida por completo, em cena calma; nada de perigo, arma ou ferimento.
- **Personagens recorrentes** (ex.: os mesmos personagens em vários episódios): guarde a descrição que funcionou e reuse-a igual;
  para crianças, descreva idade aproximada, roupa e cabelo, nunca semelhança com uma criança real.
- **Violência histórica** (batalha, conquista): mostre o antes e o depois — exércitos ao longe, bandeiras, mapas —
  e não o golpe.
- Descreva o que **deve** aparecer; lista de proibições no prompt costuma puxar exatamente o que se quer evitar.

## Imagem que passa no filtro mas sai ERRADA (não é bloqueio)

O gerador troca o lugar ou o objeto brasileiro pelo equivalente americano/europeu quando a descrição é genérica. **Descreva pelas formas**
e **olhe a imagem pronta antes de montar o vídeo** (guarde as versões erradas em `assets/_descartadas/` do clipe, para não reusá-las):

| Pedido genérico | O que saiu | O que funcionou |
|---|---|---|
| "prédio público brasileiro, colunas brancas" | Prédio americano: colunas gregas e uma cúpula ao fundo | Descreva a arquitetura pelas formas (ex.: "laje plana sobre colunas brancas curvas, paredes de vidro") e diga o que **não** tem: "sem cúpula, sem frontão, sem colunas gregas" |
| Objeto típico do Brasil pelo nome (ex.: "maquininha de cartão", "orelhão") | O equivalente americano/europeu | Descreva forma, cor e detalhes: "terminal pequeno cinza-claro com tela em cima e **teclado numérico 3×4**" |
| "camisa preta e branca" para um uniforme com **uma faixa diagonal** | Camisas com **listras verticais** (outro uniforme, que pode incomodar o público) | Descreva o padrão exato: "camisa preta lisa com **UMA faixa branca diagonal** do ombro ao quadril (uma faixa só, nunca listras verticais)"; sem escudo |
| "estádio / prédio famoso" para um lugar real específico | Saiu **outro** lugar famoso, com um monumento conhecido ao fundo: soa como erro para quem conhece | Não ilustre lugar real: peça um genérico pelas formas ("estádio antigo com muro baixo cor de creme, portão em arco, **sem estátuas nem marco famoso**") |
| "ponte sobre rio na fronteira" | Horizonte de cidade europeia com torres de igreja | "Ponte plana de concreto sobre rio largo, **mata tropical** nas duas margens, outra margem só com luzes esparsas, sem torres" |

Imagem colorida fora da paleta (ex.: água azul e céu laranja numa gravura preto-e-vermelho): dessature em PIL, mantendo só a cor de destaque.

Quadro inicial de **vídeo por IA**: o defeito do quadro vai para o vídeo inteiro. Confira em resolução nativa antes de pagar o vídeo (skill `qualidade-video-ia`).

## Quando bloquear

1. Veja em qual etapa parou (`character_references`, cena N) no `logs/pipeline.log` ou com o agente `video-status`.
2. `moderation_stage: output` → o problema é a aparência, não as palavras: reescreva a descrição do personagem.
3. **Cuidado com o custo**: `supporting_characters` e os outros campos criativos da planilha (`CREATIVE_INPUT_FIELDS`
   em `fabrica/src/kids_story_factory/models.py`) rebobinam a história para o início — roteiro e narração são refeitos e
   pagos de novo. Acerte a descrição **antes** de produzir; depois, avise quem paga do custo antes de mexer.
