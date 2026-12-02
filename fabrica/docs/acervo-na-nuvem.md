# Acervo de vídeos na nuvem (Azure Blob Storage) — opcional

Por padrão o acervo na nuvem vem **desligado** (`cloud.provider: none` no `config/settings.yaml`): os vídeos ficam no
computador, em `output/` e `data/`. Ligue quando quiser que **não fique vídeo no computador**: com a nuvem ligada, o
vídeo só existe no disco enquanto uma tarefa precisa dele; ao terminar, vai para o Azure, é conferido e o arquivo local
é apagado. Capas, roteiros, legendas e registros (arquivos pequenos) continuam no computador.

## Como ligar (uma vez)

1. Tenha uma assinatura do Azure e o [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli) instalado.
2. Escolha nomes para o grupo de recursos e a conta de armazenamento (a conta precisa ter de 3 a 24 letras minúsculas
   e números, e ser única no Azure inteiro — ex.: `stsuamarcavideos`).
3. Crie a infraestrutura com o Bicep de [infra/videos/](../../infra/videos/) (o cabeçalho de `main.bicep` tem os
   comandos `what-if` e `create`; passe os seus nomes nos parâmetros).
4. Faça `az login` neste computador com a conta que recebeu o papel *Storage Blob Data Contributor*.
5. No `config/settings.yaml`, em `cloud`: `provider: azure` e `account_url: "https://<sua-conta>.blob.core.windows.net"`.
6. Abra o app → **Conexões e ajuda → Acervo de vídeos na nuvem** e confira que aparece ✅.

| Item | Valor |
|---|---|
| Grupo de recursos | o que você escolheu (ex.: `rg-seus-videos`, região `brazilsouth`) |
| Conta de armazenamento | a que você escolheu (ex.: `stseusvideos`) |
| Contêiner | `videos` (privado) |
| Infraestrutura | [infra/videos/](../../infra/videos/) (Bicep) |

Pastas dentro do contêiner:

| Pasta | O que tem |
|---|---|
| `historias/<ID>/` | vídeo final, capa, roteiro e manifest de cada história infantil |
| `documentarios/<ID>/` | o mesmo, para documentários |
| `avulsos/<AV>/` | vídeo avulso: vídeo, versão vertical do Reels, capa, legenda e o registro |
| `aulas/<AV>/` | aula técnica trazida para o app |
| `downloads/<YT>/` | vídeo (ou só o som) baixado de um link do YouTube: arquivo, capa e registro (ver [baixar-do-youtube.md](baixar-do-youtube.md)) |
| `clipes/`, `versoes-antigas/`, `testes/` | vídeos feitos fora do app (lista em `cloud.extra` do `settings.yaml`; acrescente as suas pastas) |

## Como funciona

1. **Durante a tarefa** (produzir, remontar) o vídeo é criado no computador — o montador de vídeo precisa de arquivo.
2. **Ao terminar qualquer tarefa**, o app envia o que é novo, **lê o arquivo de volta do Azure e compara o
   conteúdo** (sha256) com o do computador. Só se for idêntico o arquivo local é apagado. Se o Azure falhar ou a
   cópia não bater, o vídeo **fica no computador** e a tarefa não falha por isso.
3. **Para assistir**, o app toca direto do Azure por um link assinado que vale 2 horas.
4. **Para enviar ao YouTube ou postar no Instagram**, o app traz o vídeo, envia e tira de novo.
5. Vídeo avulso, aula, Reels anexados pelo app e vídeos baixados do YouTube seguem o mesmo caminho. (O MP3 de um download é
   pequeno: sobe para a nuvem, mas fica no computador, pois a nuvem só tira do disco arquivo de vídeo.)
6. Junto com o vídeo saem as cópias (`output/videos`) e os pedaços temporários de montagem (`cache/clips`).

Onde ver: cada vídeo mostra "☁️ Guardado na nuvem"; em **Conexões e ajuda → Acervo de vídeos na nuvem** aparece
se sobrou algum arquivo de vídeo no computador, com o botão **Guardar tudo na nuvem agora**.

## Vídeos feitos fora do app

Clipes (`clipes/*/renders`), pacotes de aula e outros renders nascem no computador. Eles sobem e saem do disco
na próxima tarefa do app, ou na hora com `cloud-sync`. Para trabalhar de novo num vídeo que já subiu (controle de
qualidade, novo corte), traga-o com `cloud-restore --extra clipes/<nome>` e rode `cloud-sync` ao terminar. Os takes
de vídeo gerado por IA (`assets/ia/takes/*.mp4`) seguem a mesma regra: `cloud-sync` só no fim do loop de qualidade.

**Fora desta regra:** as gravações originais e os arquivos de edição das aulas (pasta de `lessons.root`). O toolkit de
edição lê essas pastas; elas não são apagadas nem enviadas sozinhas.

## Mídia dos clipes (imagens, voz e trilha)

As ilustrações de IA, a voz e a trilha de cada clipe custam dinheiro e não se refazem de graça (o `narrar.py` e o
`gerar_imagens.py` nunca regeram o que já existe). Elas moram em `clipes/<clipe>/assets/`, **fora do Git** (`.gitignore`),
então também sobem para o Azure: o `cloud.extra` do `settings.yaml` lista `**/assets/**/*.png`, `*.jpg` e `*.mp3`, e cada
arquivo vai para o mesmo caminho dentro do contêiner (`clipes/<clipe>/assets/...`).

- **Só sobe.** A nuvem apaga do computador apenas arquivo de vídeo; imagens e áudio continuam no lugar.
- **Os `.wav` não sobem** (`voz_total`, `audio_mix`): o `linha.py` e o `mixar.py` refazem de graça a partir dos mp3.
- Sobe sozinho ao fim de qualquer tarefa do app, ou na hora com `cloud-sync`.
- **Para trazer de volta** (computador novo ou arquivo apagado), na raiz do repositório (troque a conta e o nome do
  clipe; sem `--pattern` traz tudo):

```bash
az storage blob download-batch --account-name <sua-conta> --source videos --auth-mode login \
  --pattern "clipes/meu-clipe/assets/*" --destination .
```

O `cloud-restore` só conhece histórias, vídeos avulsos e downloads do YouTube; a mídia dos clipes volta por este comando.

## Segurança e custo

- **Sem chave de acesso.** A conta só aceita login do Microsoft Entra ID; o app usa o login do Azure deste
  computador (`az login`). Quem pode ler e gravar: quem recebeu o papel *Storage Blob Data Contributor* no Bicep.
- **Sem acesso público.** O link de reprodução é assinado com uma chave temporária do próprio login e expira.
- **Apagou sem querer?** Exclusão reversível por 14 dias; versões anteriores de um arquivo ficam 30 dias.
- **Custo:** depois de 30 dias o vídeo vai sozinho para a camada "cool". Guardar ~5 GB custa centavos de dólar por
  mês; assistir e baixar também é cobrado por GB, em valor parecido. Confira os preços atuais da sua região.
- **Atenção:** com a nuvem ligada e `keep_local_videos: false`, a nuvem passa a ser a **única** cópia dos vídeos
  (além do que já está publicado no YouTube).

## Linha de comando

```bash
.venv/Scripts/python.exe -m kids_story_factory cloud-status                  # o que está guardado e o que sobrou aqui
.venv/Scripts/python.exe -m kids_story_factory cloud-sync                    # envia o que falta e tira do computador
.venv/Scripts/python.exe -m kids_story_factory cloud-restore --story-id DOC001
.venv/Scripts/python.exe -m kids_story_factory cloud-restore --standalone-id AV001
.venv/Scripts/python.exe -m kids_story_factory cloud-restore --download-id YT001
```

## Se parar de funcionar

- **"o login do Azure neste computador venceu"** — rodar `az login` (com a conta que tem acesso à conta de
  armazenamento) e clicar em *Guardar tudo na nuvem agora*. Enquanto isso os vídeos novos ficam no computador; os
  antigos não tocam no app.
- **"não tem permissão no acervo"** — reaplicar a infraestrutura (cabeçalho de `infra/videos/main.bicep`).
- **Voltar a manter os vídeos no computador:** `cloud.keep_local_videos: true` no `settings.yaml`.
- **Desligar tudo:** `cloud.provider: none` (só faz sentido depois de trazer os vídeos de volta).
