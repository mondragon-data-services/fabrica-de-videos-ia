---
name: qualidade-video-ia
description: Engenharia de qualidade de vídeo realista gerado por IA (Gemini Omni e parecidos) — planeja os planos para evitar alucinação e conduz o loop inspecionar → diagnosticar → corrigir → reinspecionar, com no máximo 3 rodadas, junto com o agente `inspetor-video-ia`. Use ao produzir ou refazer vídeo por IA, ou quando alguém reclamar de braço esquisito, objeto que surge do nada, carro que derrapa ou muda de pintura, texto inventado ou qualquer coisa "estranha" num vídeo gerado.
---

# /qualidade-video-ia: até ficar bom, em no máximo 3 rodadas

Padrão avaliador-otimizador: **quem julga não é quem corrige**. O agente `inspetor-video-ia` só olha e descreve; esta skill
diagnostica e corrige; o código (`clipes/_comum/qualidade_video_ia.py`) aprova, conta as rodadas e segura o orçamento. "Perfeito"
aqui significa **nenhum defeito bloqueante nem grave depois de inspeção com prova**: o responsável pelo projeto assiste e decide, e nem o
loop nem o inspetor substituem isso.

Arquivos de apoio: [references/defeitos.md](references/defeitos.md) (o que procurar) e
[references/correcoes.md](references/correcoes.md) (como corrigir, leia antes de cada rodada).

## Antes de gastar

1. Projeto = pasta de clipe (`python clipes/_comum/novo_clipe.py <nome>`) com `producao/plano_ia.json`. Modelo de plano em
   [references/plano_ia.exemplo.json](references/plano_ia.exemplo.json).
2. **Peça ao responsável pelo projeto o teto em dólares** (`orcamento_usd`). Teto aprovado cobre as rodadas que couberem nele; nada além
   disso. Não há API de saldo: se a chave ficar sem crédito (HTTP 402), o loop para e o responsável decide.
3. **Referência real antes de desenhar.** Sujeito ou lugar que existe (carro, roupa, circuito): procure foto real com licença livre e registre em `fontes/VERIFICACAO.md`. Sem isso, o modelo inventa de memória e costuma errar a época. Prefira CC BY; CC BY-SA pode obrigar o vídeo a sair na mesma licença.
4. **Pense como diretor.** Escolha lente, luz e posição da câmera para que o plano funcione mesmo se o modelo errar o detalhe. O que o modelo não faz bem fica fora de quadro: carro lento visto de lado revela rodas paradas e fundo incoerente; câmera fixa com o carro se afastando não revela.
5. `python clipes/_comum/video_ia.py conferir clipes/<nome>`: revisão grátis do plano. Trate cada aviso: redesenhar o plano é a
   correção mais barata que existe. Mão pegando objeto é o maior risco: prefira não mostrar o contato.
6. Reconfira quais modelos existem: mudam rápido, e as páginas se contradizem.
7. Com quadro inicial: `video_ia.py quadro`, depois **abra o quadro em resolução nativa e confira anatomia, contato, texto e bíblia antes de
   pagar o vídeo**. Defeito no quadro vira defeito no vídeo inteiro. Refazer quadro custa US$ 0,10; refazer vídeo, US$ 0,51.
8. `video_ia.py gerar` um take por plano. Monte em `producao/montar.py` usando `melhor_take` (de `clipes/_comum/qualidade_video_ia.py`),
   com saída em `renders/` e **um arquivo por versão** (`<nome>_v<N>.mp4`): o loop pode ter de voltar à melhor.

## O loop

Execute **na sessão principal**: o inspetor é um subagente novo a cada versão, sem memória das anteriores.

```
python clipes/_comum/qualidade_video_ia.py evidencias clipes/<nome> --video renders/<nome>_v<N>.mp4
```

**1. Inspecionar.** Chame o agente `inspetor-video-ia` passando **só** o caminho do `brief.md`. Não conte o que foi corrigido, não
cole prompt, não diga o que espera. Salve o JSON da resposta em `clipes/<nome>/qualidade/v<N>/parecer.json`.

**2. Registrar.**
```
python clipes/_comum/qualidade_video_ia.py registrar clipes/<nome> clipes/<nome>/qualidade/v<N>/parecer.json
```
Se recusar (plano sem recorte, alerta sem resposta), devolva a lista ao mesmo inspetor com SendMessage. O veredito é o que este comando
imprime: não o reescreva nem o amacie. Situação `aprovado`, `limite_de_rodadas` ou `sem_progresso` → vá para **Encerrar**.

**3. Conferir antes de pagar.** Abra você mesmo o recorte de cada defeito bloqueante ou grave. Discordou? Anote o motivo e não gaste nele,
mas o veredito só muda se você devolver ao inspetor o ponto de discordância e ele rever o parecer. Avaliador e corretor podem ter o mesmo
ponto cego; o contrário também vale: o inspetor pode errar para mais.

**4. Diagnosticar.** Para cada defeito, a causa-raiz pela tabela de `correcoes.md`. Corrija a causa, não o sintoma: "o braço fica natural" no
prompt não conserta nada; tirar o contato do enquadramento conserta. Escolha a estratégia mais barata que resolve de fato:

| Estratégia | O que é | Custo |
|---|---|---|
| `montagem` | Cortar antes do defeito, reenquadrar, trocar a ordem, cobrir com outro plano | grátis |
| `edicao` | Editar o take em turnos (`video_ia.py editar`): troca um detalhe e preserva o que ficou bom | ~US$ 0,51 (ver o custo real no `status`) |
| `quadro` | Redesenhar o quadro inicial | ~US$ 0,10 + take |
| `prompt` | Reescrever a descrição do plano, **uma mudança de cada vez** para saber o que funcionou | ~US$ 0,51 |
| `redesenho` | Outro ângulo ou outra ação que não exija o que o modelo erra | ~US$ 0,10–0,61 |

**5. Abrir a rodada.**
```
python clipes/_comum/qualidade_video_ia.py abrir-rodada clipes/<nome> --alvos entrega=redesenho,bandeira=quadro --motivo "..."
```
O código recusa a 4ª rodada, plano que não está reprovado (plano aprovado fica travado) e estratégia repetida em defeito que persistiu. Ele
também recusa mais de um take por plano por rodada: sortear de novo o mesmo pedido não é engenharia.

**6. Corrigir.** Edite o `plano_ia.json`, gere só os alvos, remonte. Recusa do modelo (`content_blocked`) não cobra nem conta: reescreva. Volte ao passo 1
com `evidencias`.

## Encerrar

```
python clipes/_comum/qualidade_video_ia.py status clipes/<nome>
```

Mostre ao responsável: versão entregue (a **melhor**, não a última; se o melhor conjunto de takes ainda não foi montado, remonte e inspecione), pontos por versão,
o que cada rodada resolveu, **defeitos que sobraram com minutagem**, o que ninguém verificou (o som: nenhum de nós ouve), e o gasto total. Reprovado no limite é
reprovado: diga isso e dê as opções (aceitar, cortar o trecho, redesenhar com novo teto). Nova rodada depois do limite só com pedido explícito do responsável, e com um
novo projeto de loop ou zerando o estado de propósito, nunca em silêncio.

Depois do veredito do loop vem o `qa-video-final` (convite, volume, resolução), `cloud-sync` se o acervo na nuvem estiver ligado (os takes
vão para a nuvem; para voltar a trabalhar: `cloud-restore --extra clipes/<nome>`) e a publicação **só pelo app e só com decisão do responsável**.
Ao publicar, marque sempre o seletor de conteúdo alterado/sintético da plataforma. Aviso de IA na tela ou na descrição segue a regra do canal
(`CLAUDE.md`); em **conteúdo eleitoral** no Brasil o rótulo explícito é obrigatório (Res. TSE nº 23.610/2019, alterada pela 23.732/2024).

## O que fica de aprendizado

No fim de cada loop, acrescente em `correcoes.md` o que **funcionou e o que não funcionou** (uma linha, com a data e o caso).

**Casos de referência.** Depois do seu primeiro loop, copie `evals/exemplo_casos.json` para `evals/<seu-caso>.json` e troque pelos defeitos
reais que vocês confirmaram em recorte (o formato está no exemplo). Inspetor mudou? Reinspecione aqueles takes e rode
`python clipes/_comum/qualidade_video_ia.py avaliar-inspetor <parecer.json> .claude/skills/qualidade-video-ia/evals/<seu-caso>.json`.
Defeito novo que passou pelo inspetor e alguém viu assistindo vira caso novo nesse arquivo: é assim que o inspetor melhora de verdade.
**Não** deixe o inspetor ler a pasta `evals/` (o gabarito vicia o olhar).
