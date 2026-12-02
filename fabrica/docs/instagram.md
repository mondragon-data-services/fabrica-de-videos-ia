# Instagram (Reels) pelo aplicativo

O aplicativo publica Reels no **seu perfil profissional do Instagram** (`instagram.username` em
`config/settings.yaml`) a partir da parte **📸 Instagram (Reels)** de cada
vídeo em **📤 Vídeo avulso** e **🎓 Aulas técnicas**. É um segundo destino do mesmo vídeo: o YouTube continua igual.

## Para quem opera o app

1. Abra o vídeo em **📤 Vídeo avulso** e clique em **📸 Instagram (Reels)**.
2. Se existir a versão **em pé** (9:16), anexe ali. Sem ela, vai o mesmo vídeo do YouTube (deitado, com faixas). **Se o vídeo principal já é vertical (um só arquivo 9:16 para Reels e Shorts), não anexe nada:** o app posta o próprio vídeo principal.
3. Confira a **legenda** (com as hashtags) e o segundo do vídeo que vira **capa**. Clique em **💾 Salvar para o Instagram**.
4. Clique em **Postar no Instagram**, marque que assistiu e leu a legenda, e confirme.

O Instagram **não tem modo privado**: o Reels aparece na hora, para todo mundo. O aplicativo nunca posta o mesmo
vídeo duas vezes; se a postagem cair no meio, o botão **Tentar postar de novo** confere com o Instagram antes de
enviar qualquer coisa.

Padrão do projeto: toda legenda convida a curtir e seguir. Se o texto ainda não convida, o aplicativo acrescenta no
fim a frase de `instagram.caption_footer` (em `config/settings.yaml`).

## Conectar o perfil (uma vez, quem cuida da instalação)

A Meta só aceita o arquivo direto do computador pela **API do Instagram com login do Facebook**. Por isso:

- o perfil precisa ser **profissional** (Empresa ou Criador de conteúdo);
- o perfil precisa estar **ligado a uma Página do Facebook** que você administra.

Passos (os nomes dos menus da Meta mudam de tempos em tempos):

1. Em <https://developers.facebook.com>, entre com a conta que administra a Página e crie um aplicativo do tipo
   **Empresa** (ou use um que já exista). Enquanto o aplicativo estiver em modo de desenvolvimento ele já funciona
   para o seu próprio perfil; não precisa de revisão da Meta.
2. Abra o **Explorador da Graph API** (Ferramentas → Graph API Explorer), escolha o aplicativo e, em
   **Usuário ou Página**, peça um **token de usuário** com estas permissões:
   `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`
   (e `business_management` se a Página estiver dentro de um Portfólio Empresarial).
3. Clique em **Gerar token de acesso**. Na janela da Meta, marque a **Página** e o **perfil do Instagram**.
4. No aplicativo da fábrica, abra **🔌 Conexões e ajuda → 📸 Conectar o Instagram**, cole o token e, de preferência,
   o **ID do aplicativo** e a **chave secreta** (Configurações do app → Básico).
   - Com ID + chave secreta, o aplicativo troca o token por um de longa duração e guarda o **token da Página**, que
     **não vence**.
   - Sem eles, o token colado vale cerca de uma hora: serve para testar, não para o dia a dia.
   - Para não digitar toda vez, deixe `INSTAGRAM_APP_ID` e `INSTAGRAM_APP_SECRET` no `.env`.

O aplicativo guarda só o token da Página em `secrets/instagram_token.json` (pasta ignorada pelo git) e **recusa
token de qualquer outro perfil** que não seja o de `instagram.username`. Com `instagram.username` vazio, o aplicativo
aceita o token quando ele dá acesso a **um único** perfil profissional (com mais de um, peça o nome certo no `settings.yaml`).

Pela linha de comando (o token nunca vai como argumento, para não ficar em log):

```
set INSTAGRAM_ACCESS_TOKEN=<token colado do painel da Meta>
python -m kids_story_factory instagram-auth          # ou: instagram-auth --token-file caminho.txt
python -m kids_story_factory instagram-status        # perfil conectado e publicações nas últimas 24 h
python -m kids_story_factory instagram-auth --forget # desconectar
```

## Comandos (os mesmos que os botões chamam)

```
python -m kids_story_factory standalone-reels --standalone-id AV001 --file reels.mp4 --caption-file legenda.txt --cover-seconds 3
python -m kids_story_factory standalone-instagram-approve --standalone-id AV001 --by "Seu Nome"
python -m kids_story_factory standalone-instagram --standalone-id AV001 --mode STAGING --set pipeline.enable_upload=true
```

## Garantias (iguais às do YouTube)

- **Nunca em DEV** e só com `pipeline.enable_upload` ligado (o aplicativo liga só no passo de postar).
- **Só depois de aprovar**; mudar a legenda, a capa ou o arquivo pede aprovação de novo.
- **O arquivo aprovado é o que vai**: o hash gravado no registro é conferido antes do envio.
- **Nunca duas vezes**: a única chamada que cria o post (`media_publish`) só acontece depois de o estado
  `PUBLISHING` estar gravado; numa retomada, o aplicativo pergunta ao Instagram o estado do contêiner
  (`PUBLISHED` → recupera o post; `FINISHED` → publica; outro → começa um contêiner novo, que nunca virou post).
- O token só viaja no cabeçalho `Authorization`, só para `graph.facebook.com` e `rupload.facebook.com`, e é
  mascarado nos logs.

## Limites que o aplicativo confere antes de postar

| Item | Limite |
| --- | --- |
| Formato | MP4 ou MOV (H.264/HEVC + AAC) |
| Duração | 3 s a 15 min |
| Tamanho | até 300 MB (`instagram.max_file_mb`) |
| Legenda | até 2.200 caracteres, 30 hashtags, 20 menções |
| Publicações pela API | limite móvel de 24 h (o aplicativo lê o valor ao vivo antes de postar) |

A capa é um quadro do próprio vídeo (`thumb_offset`): a API só aceita imagem de capa hospedada em endereço público.

## Limite real do envio direto (medido na API em 10/10/2026)

O envio do arquivo direto do computador (`upload_type=resumable`) faz o Instagram **processar o vídeo dentro da
própria requisição**, com um teto de ~30 s. Medido com um Reels de 2:35:

| Arquivo | Resultado |
| --- | --- |
| 6 s, 1080×1920, 4 MB | passou (~22 s) |
| 20 s, 1080×1920, 11 MB | passou (~22 s) |
| 155 s, 360×640, 2 MB | passou (~22 s) |
| 155 s, 720×1280, 10 MB | resposta 400 `ProcessingFailedError`; o contêiner às vezes vira `FINISHED` logo depois |
| 60 s 1080p (37 MB), 155 s 540p (32 MB), 155 s 1080p (53–149 MB) | 400 e o contêiner fica `IN_PROGRESS` para sempre |

Não depende de capa (`thumb_offset`), do cliente HTTP (requests ou curl) nem de enviar em blocos (o servidor aceita
blocos com `offset`, mas o último dispara o mesmo processamento). Por isso o aplicativo, depois de um erro de envio,
pergunta ao contêiner por `instagram.upload_grace_seconds` antes de considerar falha.

**Consequência:** um Reels longo em boa qualidade não passa por este caminho. O caminho sem esse limite é o outro
modo oficial (`video_url`): o Instagram baixa o arquivo de um endereço público e processa em segundo plano.

## Hospedagem temporária (`instagram.staging: azure_blob`) — recomendada para Reels longos

O padrão é `instagram.staging: none` (envio direto, só vídeo leve passa). Com `instagram.staging: azure_blob`, ao postar o aplicativo:

1. envia o arquivo para um contêiner **privado** do Azure e gera um link só de leitura que vence em
   `staging_sas_minutes` (2 h);
2. cria o contêiner do Reels com `video_url` (o Instagram baixa e processa em segundo plano, ~1–2 min para 2:35);
3. publica quando o Instagram responde `FINISHED` e **apaga** o arquivo hospedado (em sucesso ou falha).

Para ligar, crie recursos só para isso, isolados do resto: um grupo (ex.: `rg-seus-reels-staging`), uma conta de
armazenamento (ex.: `stseusreelsstaging`, sem acesso público), o contêiner `instagram-reels` e uma regra de ciclo de vida
que apaga qualquer arquivo com mais de 1 dia. Ponha a cadeia de conexão no `.env` (`AZURE_STAGING_CONNECTION_STRING`) e
mude `instagram.staging` para `azure_blob`. Código em `staging.py`. Com `staging: none` o aplicativo usa o envio direto
(só vídeo leve passa).

## Como funciona por dentro

`src/kids_story_factory/providers/instagram_provider.py`:

```
POST graph.facebook.com/v25.0/{ig-user}/media        media_type=REELS, upload_type=resumable  -> contêiner
POST rupload.facebook.com/ig-api-upload/v25.0/{id}   bytes do arquivo (cabeçalhos offset / file_size)
GET  graph.facebook.com/v25.0/{id}?fields=status_code até FINISHED
POST graph.facebook.com/v25.0/{ig-user}/media_publish creation_id={id}                         -> post
```

Regras e estados em `standalone.py` (`publish_instagram`), conexão em `instagram_auth.py`, perfil simulado para
testes em `providers/mock.py` (`MockInstagramProvider`), testes em `tests/integration/test_instagram.py`.

## Chamada do seu serviço (opcional) e quando não usar

Se você preencher `instagram.service_footer` (vem vazio), a legenda recebe sozinha essa linha (ex.: "Quer vídeos como
este na sua empresa? É só me chamar aqui no direct!"). Para o vídeo que **nunca** pode levar essa linha (conteúdo
eleitoral, infantil ou de família), registre com `standalone-add --no-service-cta` (campo `no_service_cta` do vídeo
avulso); o convite a curtir e seguir continua entrando. Ainda não há caixa para isso no app: hoje só pela linha de comando.
