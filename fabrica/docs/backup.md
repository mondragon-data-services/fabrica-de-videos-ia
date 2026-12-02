# Backup do estado do app

Os **vídeos** já moram no Azure. O que só existe neste computador é o **estado**: o banco (`data/database.sqlite`), a fila de
tarefas, os vídeos avulsos cadastrados, o índice do que já foi para a nuvem e as auditorias. Se o disco falhar, sem este backup a
fábrica perde o histórico (quem foi publicado, quando, com qual link, quanto custou).

## O que o backup guarda

| Entra | Não entra (de propósito) |
|---|---|
| `database.sqlite` (cópia consistente, mesmo com o app aberto) | `secrets/` — tokens e chaves; refaz-se com os comandos de login (`youtube-auth`, `sheets-auth`, `instagram-auth`) |
| `data/` inteira: fila (`app_jobs`), `manifests`, `standalone`, `billing_audits`, `cloud_archive.json` | vídeos e imagens (os vídeos estão no Azure; `output/` e `cache/` se refazem) |
| `input/` (roteiros em Markdown e `estado.json`) | `data/backups/` (os próprios backups) |

Cada backup é um `estado-AAAAMMDD-HHMMSS.zip`. Antes de ser aceito, o programa abre o zip, confere os arquivos e roda o
`integrity_check` do SQLite no banco de dentro.

## Onde ficam

- **No computador:** `kids-story-video-factory/data/backups/auto/` — os 14 mais novos (muda com `--keep`).
- **No Azure:** contêiner `videos`, pasta `_backups/estado/AAAA/MM/`. O envio só conta depois de reler o arquivo da nuvem e bater
  o hash; se a nuvem falhar, o backup local fica e **nenhum backup local antigo é apagado**.

## Rodar à mão

```
cd kids-story-video-factory
.venv\Scripts\python.exe -m kids_story_factory backup-state              # local + Azure
.venv\Scripts\python.exe -m kids_story_factory backup-state --no-cloud   # só local
```

Código de saída: `0` tudo certo · `2` backup local feito, mas a nuvem falhou (provável: `az login` venceu) · `1` o backup falhou.

## Agendar (uma vez)

```
powershell -ExecutionPolicy Bypass -File scripts\agendar_backup.ps1            # todo dia às 03:00
powershell -ExecutionPolicy Bypass -File scripts\agendar_backup.ps1 -Remover   # desfaz
```

Roda como o seu usuário, com o seu `az login`; se o computador estiver desligado às 03:00, roda quando ligar. Resultado em
`logs\backup.log`. **Se o `az login` vencer, o backup local continua sendo feito, mas a cópia no Azure para** — o log mostra
`cloud: NOT saved`. Rode `az login` de novo.

## Restaurar

1. Feche o app (porta 8510) e o worker.
2. Baixe o zip: do Azure (`az storage blob download --account-name <sua-conta> --container-name videos --name _backups/estado/AAAA/MM/estado-….zip --file estado.zip --auth-mode login`) ou pegue em `data/backups/auto/`.
3. Guarde o estado atual antes de sobrescrever: renomeie `data/` para `data_antes_da_restauracao/`.
4. Extraia o zip na pasta `kids-story-video-factory/`: `database.sqlite` vai para `data/database.sqlite` e as pastas `data/…` e `input/…` voltam aos lugares.
5. Abra o app e confira a lista de vídeos. Rode `cloud-status` para ver se o índice da nuvem bate com o Azure.
6. Refaça os logins que precisar (`secrets/` não está no backup).

## Ainda não coberto

- Um **teste de restauração** periódico (abrir o zip do Azure num lugar à parte e conferir). Faça uma vez por trimestre.
- **Retenção no Azure:** os zips acumulam em `_backups/estado/` (≈2 MB cada). Quando passar de uns 90 dias, vale uma regra de ciclo de vida
  no Storage para apagar os antigos.
