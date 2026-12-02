# Contas e chaves

Todas as chaves ficam em **`fabrica/.env`** (o instalador cria esse arquivo a partir do `fabrica/.env.example`).
Esse arquivo nunca vai para o Git. Você só precisa das contas dos recursos que for usar: dá para começar só com
OpenAI + ElevenLabs e acrescentar o resto depois.

> Dica: sem chave nenhuma, `KSF_USE_MOCKS=true` no `.env` faz a fábrica rodar com provedores falsos (vídeo de teste,
> sem custo), bom para conhecer o app.

| Para quê | Variável no `fabrica/.env` | Onde conseguir | Obrigatória? |
|---|---|---|---|
| Roteiros, moderação e imagens | `OPENAI_API_KEY` | https://platform.openai.com/api-keys (defina um limite de gasto em *Billing*) | Sim, para histórias e documentários |
| Relatório de custos da OpenAI no app | `OPENAI_ADMIN_KEY` | https://platform.openai.com/settings/organization/admin-keys | Não |
| Narração, música, efeitos, transcrição | `ELEVENLABS_API_KEY` | https://elevenlabs.io/app/settings/api-keys (permissões: Text to Speech, Speech to Text, Music, Sound Effects) | Sim, para narrar |
| Voz padrão | `ELEVENLABS_DEFAULT_VOICE_ID` | ID de uma voz da sua biblioteca na ElevenLabs | Não |
| Publicar no YouTube | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | Google Cloud (passo a passo abaixo) | Só para publicar |
| Postar Reels no Instagram | `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET` | Meta for Developers; ver [fabrica/docs/instagram.md](../fabrica/docs/instagram.md) | Só para o Instagram |
| Hospedar o Reel por alguns minutos para o Instagram baixar | `AZURE_STAGING_CONNECTION_STRING` | Azure Storage (opcional; ver o doc do Instagram) | Só para o Instagram |
| Vídeo realista gerado por IA (clipes) | `GEMINI_API_KEY` | https://aistudio.google.com/apikey | Não |

## YouTube (OAuth "Desktop app")

1. Em https://console.cloud.google.com crie um projeto só para isto.
2. *APIs e serviços > Biblioteca*: ative **YouTube Data API v3** (e **YouTube Analytics API**, se for usar o agente
   `analista-youtube`).
3. *Tela de consentimento OAuth*: tipo **Externo**, adicione o seu e-mail como **usuário de teste**.
4. *Credenciais > Criar credenciais > ID do cliente OAuth > App para computador*. Copie o ID e o segredo para o `.env`.
5. No app, abra **🔌 Conexões e ajuda** e use o botão de conexão do YouTube (ou, no terminal, dentro de `fabrica/`:
   `.venv\Scripts\python.exe -m kids_story_factory youtube-auth`). O token fica em `fabrica/secrets/` (fora do Git).

Enquanto o app do Google estiver "em teste", o token expira a cada 7 dias: é só conectar de novo.

## Acervo na nuvem (Azure, opcional)

A fábrica pode guardar todo vídeo pronto no Azure Blob Storage e apagar a cópia local
([fabrica/docs/acervo-na-nuvem.md](../fabrica/docs/acervo-na-nuvem.md)). A infraestrutura está em `infra/videos/`
(Bicep): troque os nomes de exemplo pelos seus antes de implantar. O acesso usa o seu `az login`, sem chave no `.env`.

## Boas práticas

- Uma chave por pessoa e por máquina; revogue a de quem sair do projeto.
- Limite de gasto em todo provedor pago. A fábrica também tem teto por vídeo e por lote (`budget.max_story_cost_usd`
  e `budget.max_batch_cost_usd` em `fabrica/config/settings.yaml`),
  e o vídeo por IA não gasta sem `orcamento_usd` aprovado no plano do clipe.
- Vazou? Veja [SECURITY.md](../SECURITY.md).
