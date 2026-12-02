---
name: tendencias
description: Pesquisa de assuntos em alta no Brasil e no mundo (Google Trends + Google Notícias + busca na web) para gerar pautas de vídeo e de Reels que façam o canal do YouTube e o perfil do Instagram do projeto crescerem, dentro do nicho definido no CLAUDE.md da raiz. Use quando o responsável pelo canal pedir o que está em alta, ideias de vídeo, pauta da semana ou calendário de conteúdo.
---

# /tendencias — pautas a partir do que está em alta

Objetivo: transformar o que as pessoas estão buscando hoje em **pautas que o canal consegue fazer bem**. Trabalho
longo ou recorrente: delegue ao agente `pesquisador-de-tendencias` (ele já carrega esta skill).

## 1. Coletar (script, sem chave)

```bash
fabrica/.venv/Scripts/python.exe .claude/skills/tendencias/scripts/trends.py     # Linux/macOS: fabrica/.venv/bin/python
```

- Padrão: Google Trends de **BR, US, GB e PT** (não existe feed "mundo"; esses países fazem esse papel), manchetes
  do Google Notícias BR e US, e notícias dos últimos 7 dias dos nichos do canal, listados em `.claude/skills/tendencias/nichos.txt` (edite com os assuntos do
  **seu** canal; o nicho e as linhas editoriais também ficam descritos no `CLAUDE.md` da raiz).
- `--geo BR US ES` troca os países; `--topic "docker" --topic "energia solar"` troca os nichos; `--json` devolve os
  dados estruturados (use para cruzar termos); `--limit 25` aumenta as listas.
- O Trends dá o termo, o volume aproximado e as notícias que o explicam. Um termo que aparece em mais de um país é
  assunto mundial; só no BR é assunto local.
- Os feeds do Google Notícias são para leitura de manchetes. Nunca copie o texto de uma notícia para roteiro,
  legenda ou descrição.

## 2. Aprofundar (busca na web)

Para cada candidato forte, antes de virar pauta:

1. Confirme **o que aconteceu e quando** em duas fontes confiáveis. Anote os links.
2. Veja se o assunto está **subindo, no pico ou caindo** — pauta que já passou do pico só vale se for atemporal.
3. Veja o que já existe em vídeo sobre o tema e qual ângulo ainda falta (busca na web: `<tema> vídeo YouTube`, em
   português). A busca na web nem sempre devolve vídeos: se não deu para ver, escreva "concorrência não verificada"
   em vez de afirmar que ninguém fez.
4. Olhe as datas das próximas 2–4 semanas (jogos, lançamentos, efemérides, feriados): pauta com data marcada dá
   tempo de produzir e chega antes do pico. Um clássico de futebol ou um lançamento anunciado são bons exemplos.

## 3. Encaixar nas linhas do canal

As linhas editoriais do canal ficam no `CLAUDE.md` da raiz (seção do canal). Se ele não trouxer, use a tabela abaixo como
ponto de partida e diga no relatório que o nicho ainda não foi definido.

| Linha | O que entra | Formato | Como produz |
|---|---|---|---|
| Técnico (o assunto do seu nicho) | Lançamento, mudança de ferramenta, polêmica técnica, "como funciona" do assunto do momento | Aula 8–20 min + Reels de 60 s | Aula gravada ou narrada (`aulas-tecnicas`, skill `video-tecnico`) |
| Documentário / história | Efeméride, personagem ou tema histórico que voltou à conversa, ciência e engenharia por trás da notícia | 8–15 min | Planilha ou `input/roteiros/*.md` na fábrica |
| Clipe / data comemorativa | Clássico de futebol, feriado, orgulho nacional, grande evento | 1–3 min + vertical (Reels e Shorts) | `clipes/` (skills `music-to-video` e `general-video`) |
| Infantil | **Não surfa notícia.** Só datas comemorativas e temas atemporais | 5–10 min | Planilha na fábrica |

Fica de fora: tragédia e sofrimento de pessoa real; boato não confirmado; política e eleição (só se o responsável pedir,
com equilíbrio entre os lados e as regras de `clipes/README.md`); assunto em que o canal não tem nada a acrescentar.

## 4. Dar nota (1 a 5 em cada critério)

- **Força do sinal** — volume no Trends, número de países, quantidade de veículos cobrindo. Assunto técnico quase
  nunca aparece no Trends geral: para ele, **data oficial marcada** (lançamento, versão, evento) ou várias matérias
  de veículo de nicho na semana valem como sinal — até 4; 5 só com volume de busca medido. O volume do Trends vem
  em faixas ("1000+"), então compare termos só dentro do mesmo país.
- **Encaixe** — tem a ver com uma linha do canal e com quem já assiste? Pauta que continua um vídeo já publicado
  (ex.: um segundo vídeo sobre um tema que já foi bem no canal) ganha ponto: aproveita público e pode citar o vídeo anterior.
- **Janela** — dá para publicar antes de o assunto esfriar, **contando o tempo de produção**? (clipe ou aula
  narrada: alguns dias; documentário: mais.) Se não dá, a nota é 1, por melhor que seja o assunto.
- **Ângulo próprio** — o canal explica algo que os outros não explicaram?
- **Vida longa** — continua sendo buscado depois que a notícia passar?

Some as notas. Empate: ganha a pauta que serve ao mesmo tempo ao YouTube (vídeo longo) e ao Instagram (Reels).

## 5. Relatório — `tendencias/AAAA-MM-DD.md`

1. **Resumo** — 3 linhas: o que está dominando as buscas no Brasil e no mundo hoje.
2. **Top pautas** (até 8, em ordem de nota; em dia fraco entregue menos — não complete a lista com pauta ruim).
   Fato que ficou só com fonte secundária ou sem conferência vai marcado "a confirmar" na própria pauta. Para cada uma:
   - Título de trabalho e linha do canal
   - Sinal: termo, volume, países, manchete que explica, data
   - Ângulo: a pergunta que o vídeo responde
   - Formato e duração; se rende Reels, qual recorte
   - Título de YouTube sugerido (honesto, sem caixa-alta gritando nem promessa falsa) e 5–8 palavras-chave
   - Prazo: publicar até quando, e por quê
   - Nota (5 critérios) e riscos (direito de imagem, fato ainda incerto, assunto sensível)
   - Fontes (links)
3. **Datas no radar** — próximas 2–4 semanas.
4. **Descartados** — o que estava em alta e ficou de fora, com o motivo em uma linha.
5. **Fontes que falharam** na coleta, se houver.

## Depois da pesquisa

A pauta escolhida segue o fluxo normal: roteiro → agente `revisor-de-roteiro` → produção → agente
`qa-video-final` → publicação pelo app (sempre por uma pessoa). Todo vídeo leva o convite de curtir e se inscrever no começo
e no fim; no Instagram, "curtir e seguir o perfil"; no vertical único (Reels + Shorts), o convite cita as duas plataformas.
