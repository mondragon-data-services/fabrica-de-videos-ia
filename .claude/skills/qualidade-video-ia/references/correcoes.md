# Correções: da causa-raiz ao conserto

Corrija a causa. Uma mudança de cada vez em cada plano, senão não se sabe o que funcionou.

## Por defeito

| Defeito | Causa-raiz provável | Primeira tentativa | Se persistir |
|---|---|---|---|
| Mão ou braço errado no contato | O modelo não entende a oclusão entre mão, objeto e estrutura | `montagem`: cortar antes do contato | `redesenho`: mostrar o antes e o depois, sem o contato; fundo, costas ou contraluz; mão escondida pelo próprio objeto |
| Braço saindo de lugar impossível | Pose desenhada de um ângulo que esconde o ombro | `quadro`: pose que mostra ombro e cotovelo | `redesenho`: ângulo de trás, ou braço já erguido em silhueta |
| Objeto surge ou cresce | Cenário aberto, muita área para inventar | `prompt`: teleobjetiva e fundo desfocado | `redesenho`: enquadramento mais fechado, ou cortar antes |
| Sujeito "derrapa" e só depois anda | Plano veloz a partir de imagem parada | `prompt`: só texto, "already at full speed from the very first frame" | `montagem`: cortar o primeiro segundo; peça 1 s a mais para isso |
| Muda de pintura, roupa ou número | Sem referência, ou prompt longo | `quadro` com referência (quadro de um plano aprovado) | Descrever a peça de um jeito só, igual em todos os planos |
| Manga ou roupa muda entre planos | Quadros desenhados sem a mesma referência, sem a bíblia no prompt | `quadro`: usar `congelar` num quadro do plano anterior como referência e escrever a cor no prompt | Plano em que aquela peça não aparece |
| Corte não pedido | Várias ações no pedido, ou extensão em turnos | `prompt`: uma ação, "single continuous shot", 5 s | Dividir em dois planos e montar no ffmpeg |
| Zoom ou movimento de câmera exagerado | Pedido vago ("slowly pushing in") | `prompt`: "locked-off camera", câmera parada | `montagem`: usar só o trecho bom |
| Texto inventado | O modelo desenha texto como forma | `montagem`: reenquadrar para tirar o texto | `redesenho`: ângulo ou desfoque que esconda; texto legível entra por cima na montagem, nunca gerado |
| Céu ou luz oscilando | Cada trecho reinterpreta a luz | `prompt`: uma luz só, e mudança de luz fica na fusão entre planos | `montagem`: fusão + correção de cor |
| Multidão estranha | Plano próximo demais | `redesenho`: multidão ao fundo, desfocada, em ângulo de costas | Cortar o plano |
| Lugar errado | Modelo não conhece a geografia real | `quadro`: desenhar pelas formas (ver `prompt-de-imagem-seguro`) | Plano fechado que não dependa do lugar; dizer ao responsável que o lugar real não se reproduz |
| Buraco de som | Áudio nativo fraco | `montagem`: camadas de som (ElevenLabs), de graça se já existem | Gerar o som que falta |

## O que já se sabe sobre o modelo (Gemini Omni, primeiros testes)

- **Funcionou**: 5 s pedidos no prompt; uma ação por plano; teleobjetiva com fundo desfocado; plano veloz só com texto; plano lento a partir de quadro com a pose desenhada.
- **Não funcionou**: extensão em turnos com várias ações (corte não pedido, areia, cone); nome de câmera no prompt (virou texto escrito na carroceria); "no logos, no text" (ignorado).
- **Imagem como referência**: `image_to_video` (a imagem é o 1º quadro) funciona. Forçar `task: reference_to_video` deu `content_blocked` duas vezes, mesmo sem marcas; causa não isolada e recusa não cobra. A documentação recomenda decidir pelo prompt e só usar `task` se isso falhar, e proíbe imagens de "certas pessoas reconhecíveis". Campo `referencias_video` do plano: imagens sem `task`; **funcionou nos testes** (duas fotos reais do sujeito, sem bloqueio): é o caminho para plano veloz com carro real, sem quadro parado. Continuidade comprovada: referência no gpt-image, depois quadro no Omni.
- **Ainda não testados**: primeiro + último quadro (duas imagens e a transição no prompt), promissor para contato de mão; edição em turnos com `previous_interaction_id` ("make X invisible"), promissora para defeito pontual, preço não informado; edição de vídeo enviado (até 10 s; não existe em todas as regiões). Vídeo como referência (até 3 clipes de 3 s) é duvidoso: um post do Google disse que o modelo não processava direito, e há relato de `content_blocked` no fórum. Teste um de cada vez, começando pelo mais barato.
- **Som**: o nativo pode sair quase mudo em plano calmo; medir por segundo e completar com camadas. A torcida gerada se esvai depois de ~10 s.

## Registro do que cada loop ensinou

Acrescente uma linha por achado: data, caso, defeito, estratégia, resultado (funcionou / não funcionou). As linhas abaixo são um **exemplo**
(um clipe fictício de corrida de carro na chuva, em vários planos) e ficam como ponto de partida; apague-as quando tiver os seus achados.

| Data | Caso | Defeito | Estratégia | Resultado |
|---|---|---|---|---|
| exemplo | Corrida na chuva | Carro derrapa no início | `prompt`: só texto, já em velocidade | Funcionou (v1 → v2) |
| exemplo | Corrida na chuva | Areia, cone, poeira no plano aberto | `redesenho`: teleobjetiva com fundo desfocado | Funcionou, mas o fundo desfocado eliminou a geografia reconhecível do lugar |
| exemplo | Corrida na chuva | Mão sai de trás do capacete | `quadro`: pose desenhada | Em parte. Num plano o braço ficou coerente, mas o quadro trouxe dois mastros. No outro o braço brotou sem ombro, e manga, luva, capacete e mastro mudaram entre os planos: os dois quadros não usaram um ao outro como referência |
| exemplo | Corrida na chuva | Fundo vira de noite para dia durante o plano | — | Pedido de "slowly pushing in" trouxe também um zoom muito maior que o pedido. A testar: câmera parada |
| exemplo | Corrida na chuva, rodada 1 | Zoom trocando fundo e luz, chuva sumindo, texto legível numa peça | `redesenho`: quadro já fechado + "locked off on a heavy tripod" | Funcionou: fundo, chuva e câmera ficaram estáveis, e a peça com texto saiu de cena |
| exemplo | Corrida na chuva, rodada 1 | Dois mastros na bandeira | `redesenho`: quadro com "one single straight pole", visível inteiro | Funcionou |
| exemplo | Corrida na chuva, rodada 1 | Braço sem origem; manga, luva e mastro trocados entre planos | `redesenho`: os dois quadros com a mesma referência (quadro de um take) e a mesma pose | Funcionou: é o que mais rendeu na rodada |
| exemplo | Corrida na chuva, rodada 1 | Lugar irreconhecível | `redesenho`: zebra, faixa e prédios descritos pelas formas | Em parte: parece um circuito, mas não dá para confirmar qual |
| exemplo | Corrida na chuva, rodada 1 | **Novo**: carro quase parado com o fundo correndo | Efeito colateral de "camera tracks alongside": virou órbita em volta do carro | Não funcionou. A testar: câmera parada em panorâmica, carro cruzando o quadro |
| exemplo | Corrida na chuva, rodada 1 | **Novo**: bandeira nacional em close com o desenho errado e lema errado | Efeito colateral de trazer a bandeira para perto, com a referência já distorcida | Não funcionou |
| exemplo | Corrida na chuva, rodada 2 | Bandeira em close com desenho e lema errados | `quadro`: bandeira real (domínio público) como referência no gpt-image, menor e fora de foco | **Funcionou**: sem defeito grave. O lema virou um pontilhado que não se lê (leve), melhor que texto errado |
| exemplo | Corrida na chuva, rodada 2 | Carro quase parado com o fundo correndo | `prompt`: tripé em panorâmica, "wheels spin", fundo em um sentido só | **Não funcionou**: rodas quase paradas e fundo correndo em sentidos opostos. Descrever o giro das rodas não adianta: em velocidade baixa elas aparecem nítidas. No plano veloz, o borrão disfarçou |
| exemplo | Corrida na chuva, rodada 2 | Desenho da bandeira colapsando ao tremular | `quadro`: bandeira real como referência | Não resolveu: o quadro inicial ficou certo, e o defeito surge no movimento. Bandeira tremulando grande no quadro é risco; bandeira pendurada na chuva se manteve |
| exemplo | Corrida na chuva, v3 | **Carro andando de ré, visto por quem assistiu de primeira** | — | Falha do processo: o inspetor descreveu, mas deu "grave" com dúvida, e a nota escolheu esse take. Movimento impossível agora é bloqueante. Em carro lento visto de lado, acompanhar com a câmera não funcionou nas duas tentativas: use câmera fixa, com o carro se afastando |
| exemplo | Corrida na chuva | Carro não parecia o real | — | Falha de pesquisa: sem foto real, o modelo desenhou um carro de outra época e outra cor. **Antes do 1º quadro, procure foto real com licença livre do sujeito e do lugar** (Wikimedia Commons, API `imageinfo` com `extmetadata`) |
| exemplo | Corrida na chuva | Faixas pretas só num plano | Efeito de "anamorphic" no estilo do prompt | Evite a palavra, ou aplique o mesmo formato a todos os planos na montagem (grátis) |
| exemplo | Corrida na chuva | Carro saindo de ré na tentativa anterior | `redesenho`: câmera fixa, com o carro se afastando de costas | **Funcionou**: o carro anda para longe e o fundo fica parado |
| exemplo | Corrida na chuva | Número de outro carro no punho do piloto | Veio do quadro com referências reais | Foto real traz número e marca de quem aparece nela; confira texto e número no quadro antes de pagar |
| exemplo | Processo | A nota do mesmo take mudou entre inspeções (4 → 11) | — | Inspetores novos variam: compare defeitos, não só o total. O total serve de indício, e a régua ainda precisa de calibragem |
| exemplo | Corrida na chuva | Texto inventado e uma peça de cor errada | `edicao`: pedir para trocar três detalhes no take | **Não funcionou**: a edição apagou toda a pintura do carro (patrocínios, faixas e número) e a nota piorou (44 → 155). Ela refaz o vídeo inteiro: não use em objeto com pintura detalhada; peça uma mudança só, ou nem use |
| exemplo | Corrida na chuva | Capuz que sai sozinho na torcida | `montagem`: usar só o trecho seguinte, em câmera lenta | Funcionou, de graça |
| exemplo | Corrida na chuva | Faixas pretas só em um plano | `montagem`: formato de cinema igual em todos os planos | Funcionou, de graça |
| exemplo | Processo | O loop parou em `sem_progresso` com uma rodada sobrando (95 → 99 → 194) | — | A parada funcionou como regra, mas o total mistura plano refeito, rigor do inspetor e plano novo. Antes de confiar nela, compare os defeitos por plano |
| exemplo | Corrida na chuva | Melhor combinação de takes depois da parada | `montagem`, de graça | Funcionou: 70 pontos contra 95 da primeira versão. Sempre monte os melhores takes de cada plano antes de encerrar |
| exemplo | Corrida na chuva | Foto real como referência | — | Pintura e roupa melhoraram muito, mas o modelo só mantém o desenho em plano fechado; texto e marcas continuam deformando. Referência não resolve texto |
| exemplo | Processo | Um clipe com dois formatos (9:16 e 16:9) | O `aspecto` do `plano_ia.json` vale para o projeto inteiro | Um projeto de loop por formato (`reels/` e `youtube/`, cada um com o seu `producao/plano_ia.json` e o seu `qualidade/`), com o teto dividido entre eles |
