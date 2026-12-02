# Fábrica — pipeline de vídeos narrados (histórias e documentários)

> Parte do repositório **fabrica-de-videos-ia**. O jeito mais fácil de instalar tudo é o `instalar.ps1` na raiz do
> repositório (ele cria o ambiente Python desta pasta, instala as skills do Claude Code e confere FFmpeg/Node).
> Também faz **documentários** (aba `Documentarios` da planilha ou roteiros em `input/roteiros/`), vídeos avulsos,
> aulas técnicas, Reels no Instagram e downloads do YouTube — tudo pelo app.

Automated pipeline that turns **one spreadsheet row (or Markdown script)** into an **original, safe, narrated and illustrated video** — a children's story or a documentary — (MP4 1920x1080, H.264/AAC) — validated by a quality gate and ready for (or uploaded to) YouTube.

```
stories.xlsx ─► validate ─► story script (JSON) ─► safety + originality ─► Character Bible + Visual Bible
   ─► ElevenLabs narration (per scene, measured) ─► duration window check (rewrite if out of range)
   ─► character reference sheets ─► OpenAI scene images ─► Ken Burns clips + crossfades + music/SFX mix (FFmpeg)
   ─► thumbnail ─► QUALITY GATE ─► human approval ─► YouTube (resumable, private first) ─► processing ─► PUBLISHED
```

Priorities, in order: **safety → originality → quality → retention → consistency → volume**.

---

## 1. Requirements

| Tool | Version | Notes |
|---|---|---|
| Python | 3.12+ (tested on 3.14) | |
| FFmpeg + FFprobe | 6+ (needs `zoompan`, `xfade`, `loudnorm`, `sidechaincompress`, libx264, libmp3lame) | on PATH, or `FFMPEG_PATH`/`FFPROBE_PATH`; the WinGet links folder is auto-detected on Windows |
| OpenAI API key | text + images + moderation | |
| ElevenLabs API key | text-to-speech (optional `speech_to_text` permission for narration QA) | |
| Google OAuth client (Desktop app) | YouTube Data API v3 | only for upload |

## 2. Setup

```bash
cd fabrica
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on Linux/macOS)
pip install -r requirements.lock  # the exact versions that pass the tests (or: pip install -e ".[dev,dashboard]" for latest)
pip install -e . --no-deps
python -m kids_story_factory init  # folders, input/stories.xlsx template, .env, licensed procedural music/SFX
# edit .env (keys) and input/stories.xlsx (your stories)
python -m kids_story_factory dry-run
```

## 3. Environment variables (`.env`, never committed)

| Variable | Required | Description |
|---|---|---|
| `KSF_MODE` | no (DEV) | `DEV` never uploads, caps the batch, cheap parameters · `STAGING` real content, uploads **private only** · `PRODUCTION` full publication (still requires `enable_upload`) |
| `OPENAI_API_KEY` | yes (real runs) | scripts, character bible, safety review, moderation, images |
| `OPENAI_ORG_ID`, `OPENAI_PROJECT_ID` | no | scope requests to an org/project |
| `ELEVENLABS_API_KEY` | yes (real runs) | narration; needs *text_to_speech* + *voices_read* (and *speech_to_text* if narration QA is enabled) |
| `ELEVENLABS_DEFAULT_VOICE_ID` | no | overrides `elevenlabs.voice_id` when a row has no `voice_id` |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | for upload | OAuth "Desktop app" client (alternative: `secrets/client_secret.json`) |
| `YOUTUBE_TOKEN_PATH` | no | default `secrets/youtube_token.json` (git-ignored, chmod 600) |
| `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET` | no | Meta app used only to turn the pasted Instagram token into one that does not expire (the token itself is pasted in the app and kept in `secrets/instagram_token.json`) |
| `FFMPEG_PATH`, `FFPROBE_PATH` | no | explicit binaries |
| `KSF_CONFIG_DIR`, `KSF_PROJECT_ROOT` | no | alternative config dir / project root |
| `KSF_USE_MOCKS` | no | `true` = every provider offline and free (demos/tests) |
| `DASHBOARD_TOKEN`, `DASHBOARD_ALLOWED_HOSTS`, `DASHBOARD_SECRET_KEY`, `DASHBOARD_DEBUG` | no | dashboard hardening when exposed beyond localhost |

Secrets are read only from the environment, wrapped in `SecretStr`, and redacted from every log sink (known values + key/token patterns).

## 4. Configuration (`config/`)

* **`settings.yaml`** — models (never hardcoded), sizes, voice, audio mix, video encoding, thumbnail, quality thresholds, YouTube, retries, concurrency caps, **budget** and **pricing** (estimation), plus per-mode overlays.
  Current defaults (verified against official docs / the account's model list on 2026‑09‑14):
  `gpt-5.6-terra` (structured scripts), `gpt-image-2.5-flare` (generation), `gpt-image-2.5-sunburst` (reference-guided scene edits), `omni-moderation-latest`, ElevenLabs `eleven_multilingual_v2` with a premade voice.
* **`prompts.yaml`** — every prompt is versioned (`version`, `objective`, `system`, `template`, `output_schema`). Versions feed cache keys and manifests.
* **`styles.yaml`** — Visual Bible presets described by characteristics only, the list of forbidden brand/studio/artist references and continuity rules.
* **`safety.yaml`** — deterministic kid-safety terms (block/review) in pt/en/es.

## 5. Spreadsheet (`input/stories.xlsx`, sheet `Stories`)

Required: `story_id, title_seed, theme, age_min, age_max, duration_minutes, protagonist, supporting_characters, setting, moral, language, voice_id, visual_style, music_mood, publication_status, scheduled_at`.
Optional overrides: `youtube_title, youtube_description, youtube_tags, youtube_category_id, youtube_playlist_id, youtube_privacy, youtube_language, approval_mode`.
Written back by the pipeline: `status, started_at, completed_at, script_path, manifest_path, audio_path, thumbnail_path, video_path, youtube_video_id, youtube_url, error_message, retry_count, estimated_cost` (skipped with a warning if the file is open in Excel — run `sync-sheet` later).

## 6. CLI

```bash
python -m kids_story_factory validate                      # sheet + config + keys presence
python -m kids_story_factory dry-run                       # + live read-only key/model/voice/quota checks, cost estimate; generates nothing
python -m kids_story_factory generate --story-id 001       # one story (resumes from its checkpoint)
python -m kids_story_factory generate --story-id 001 --until SCRIPT_APPROVED
python -m kids_story_factory batch                         # all PENDING / in-progress rows (queue, parallel cap, batch budget)
python -m kids_story_factory resume                        # continue started stories from checkpoints
python -m kids_story_factory render  --story-id 001 [--force]
python -m kids_story_factory quality --story-id 001
python -m kids_story_factory approve --story-id 001 [--script] [--by name]
python -m kids_story_factory upload  --story-id 001 --mode STAGING [--force-reupload]
python -m kids_story_factory status [--story-id 001] [--json]
python -m kids_story_factory costs | voices | assets | sync-sheet | youtube-auth
# legacy form from the spec:
python -m kids_story_factory.main --input input/stories.xlsx [--story-id 001] [--resume] [--dry-run]
```
Add `--mock` to any command to run fully offline with deterministic mock providers (no cost).

## 7. Pipeline states

`PENDING → VALIDATED → SCRIPT_GENERATED → SCRIPT_APPROVED → VISUAL_BIBLE_CREATED → AUDIO_GENERATED → IMAGES_GENERATED → VIDEO_RENDERED → THUMBNAIL_GENERATED → QUALITY_CHECKED → READY_TO_UPLOAD → UPLOADING → UPLOADED → YOUTUBE_PROCESSING → PUBLISHED`, error states `FAILED`, `RETRY_PENDING`, `BLOCKED` (with `error_code`: `BUDGET_EXCEEDED`, `SAFETY_BLOCKED`, `ORIGINALITY_BLOCKED`, `DURATION_OUT_OF_RANGE`, `QUALITY_GATE_FAILED`, `UPLOAD_UNCERTAIN`, `YOUTUBE_QUOTA_EXCEEDED`, …).
A stage never advances if the previous one failed; re-running resumes at the last successful checkpoint.

## 8. How the guarantees are implemented

| Requirement | Implementation |
|---|---|
| Deterministic, persistent artifacts | `output/stories/<id>/` holds `manifest.json`, `script.json`, `prompts.json`, `config_snapshot.yaml`, `character_bible.json`, `visual_bible.json`, `audio/`, `images/`, `video/`, `thumbnail/`; the manifest (mirrored in `data/manifests/`) is the source of truth; SQLite (`data/database.sqlite`) indexes stories, scenes, assets, runs, api_usage, youtube_uploads, quality_checks, originality |
| Idempotency / cache | content hashes: text `cache/text/`, narration `SHA256(text+voice_id+model_id+voice_settings+output_format[+stitching])` → `cache/audio/`, images `cache/image/`, clips `cache/clips/`; paid outputs are cached immediately after the API returns |
| Partial failures | per-scene audio/image checkpoints; only failed scenes are regenerated |
| Duration | real narration is measured with FFprobe; the projected video length must fall in `target ± 9.375%` (8 min → 7m15s–8m45s); otherwise `DURATION_OUT_OF_RANGE` → script length rewrite (bounded) → only changed narration is regenerated |
| Sync | `scene = lead_in + narration + tail`, `tail ≥ crossfade`: narration is never cut, images stay until narration ends |
| Visual consistency | Character Bible pasted into every prompt + character model sheets used as reference images (`images.edit`) + consistency checks (canonical text/signature traits present, uniform sizes, palette outliers) |
| Child safety | script: terms + moderation + LLM kids review; second textual check on final image prompts before any image is paid for |
| Originality | name-normalised fingerprints (narration shingles, logline, moral, structure, species) — renaming the hero does not bypass it (embeddings can replace `similarity()` later) |
| Retry | only 429/5xx/timeouts, `delay = base·2^attempt + jitter`, capped and bounded; 400/401/403/422 never retried |
| Budget | estimated before every paid call; `BUDGET_EXCEEDED` blocks the story or stops the batch — never silently |
| Music/SFX licensing | `assets/*/library.json` requires `file, source, license, commercial_use, attribution_required`; nothing is downloaded; `init` synthesises original license-clean beds/effects; attribution text is added to descriptions when required |
| Mix | Narration > SFX > Music: music −24 dB, ducked by sidechain compression, fades in/out, EBU R128 loudness normalisation |
| Upload safety | requires non-DEV mode, `enable_upload: true`, passed quality gate, approval; privacy forced `private` in STAGING and for unverified API projects; idempotency marker in the description; intent persisted before upload and video id right after; interrupted uploads are recovered by marker, never blindly duplicated; processing polled until `succeeded`/`failed` |
| Observability | JSON logs `logs/pipeline.log`, `logs/errors.log` (stage, status, duration_ms, model, request_id, cost, input_hash); `pipeline_runs` and `api_usage` tables |

## 9. Quality gate (blocks publication on any critical failure)

content safety → script validation → audio validation (incl. duration window) → narration transcript (optional, Scribe) → image validation → visual consistency → video validation (codec, 1920x1080, 16:9, fps, duration, faststart, full decode) → metadata validation → thumbnail validation → originality → budget → **final score ≥ `quality.min_score`**.

## 10. YouTube

1. Google Cloud: enable *YouTube Data API v3*, create an OAuth client of type **Desktop app**, add your Google account as a **test user** on the consent screen.
2. Put `YOUTUBE_CLIENT_ID`/`YOUTUBE_CLIENT_SECRET` in `.env`, then run `python -m kids_story_factory youtube-auth` (browser consent; token saved to `secrets/`).
3. Set `pipeline.enable_upload: true`, run with `--mode STAGING` (private). Unverified API projects can only upload private videos until Google's audit; the pipeline treats this as configuration (`youtube.api_project_verified`).
4. Scopes: `youtube.upload` (insert/thumbnails), `youtube.readonly` (processing polling), `youtube.force-ssl` (playlists). Changing scopes forces re-authorization.
5. `made_for_kids: true` and `containsSyntheticMedia: true` are sent explicitly. Custom thumbnails require a verified channel (failure is logged, not fatal). Quota errors put the story in `RETRY_PENDING / YOUTUBE_QUOTA_EXCEEDED`.

### Instagram (Reels)

A standalone video or lesson can also be posted as a Reel on your profile (`instagram.username`) from its
**📸 Instagram (Reels)** panel in the app: optional vertical version, caption, approval, one button. It uses the
Instagram API with Facebook Login (the only official flow that takes a local file) and keeps the same guarantees as
the YouTube upload — never in DEV, only after approval, the exact approved file, never twice. Instagram has no private
mode, so the approval dialog is the only gate. Setup (professional account linked to a Facebook Page, token pasted
once in *Conexões e ajuda*), commands and limits: [`docs/instagram.md`](docs/instagram.md).

## 11. Fábrica de Vídeos — operator app (Streamlit)

Button-only app for a non-technical operator (Portuguese UI). **Double-click `Abrir app.bat`**
(or run `streamlit run src/kids_story_factory/app/streamlit_app.py`); it opens at http://localhost:8510
(`.streamlit/config.toml`; change the port there if 8510 is taken) and is only reachable from this computer.

| Page | What the operator does |
|---|---|
| Início | “What needs you now”: stories to review, to publish, new rows, problems — one button each; live progress; recent videos with views/likes |
| Histórias | Every spreadsheet row as a card: cover, plain-language status, progress, next step button, filters and search |
| Revisar e publicar | Video player, cover, YouTube title/description preview, quality checklist in plain words, script with scenes and audio, **Aprovar e enviar** (requires “I watched it”), **Publicar para todos**, redo cover/video/script |
| Produção | Live steps (“Gravando a narração”, “Desenhando as cenas”…), queue with cancel, history with recovery buttons |
| Custos e limites | Month spend, average per story, voice characters left (≈ stories), YouTube uploads today, cost per story |
| Vídeo avulso / Aulas técnicas | A finished video made outside the factory: review, **Aprovar e enviar ao YouTube**, visibility; and the **📸 Instagram (Reels)** panel (vertical version, caption, **Postar no Instagram**) |
| Conexões e ajuda | Green/red health of OpenAI, ElevenLabs, YouTube channel, Instagram profile, spreadsheet, FFmpeg; reconnect buttons (Google login), **Conectar o Instagram** (paste the token once); FAQ |

How it works:
- The UI only **enqueues jobs** (`data/app_jobs/*.json`); a detached **worker** (`python -m kids_story_factory.app.worker`)
  runs them one at a time through the same tested CLI commands, so productions continue if the browser/app is closed.
  Interrupted jobs are detected and resumed safely from pipeline checkpoints.
- Guard rails: confirmation dialogs, duplicate-click protection, voice quota check before producing (estimate based on
  real billed characters per minute), publish only after quality gate + approval.
- Every 5 minutes the app **reconciles with YouTube** (e.g. a video made public in YouTube Studio) and updates the
  spreadsheet.
- Config: `app:` in `settings.yaml` (operator name, production mode, default upload privacy, refresh interval, the
  optional call to your own service — `service_cta`, empty = off). Step-by-step guide for the operator: `docs/manual-do-app.html`.

### Claude Code (optional)

`.mcp.json` connects Claude Code to the ElevenLabs MCP servers. The ElevenLabs skills (`text-to-speech`, `speech-to-text`,
`music`, `sound-effects`, `setup-api-key`) are not copied into this repository: the root installer adds them with
`npx skills add elevenlabs/skills`, so they stay up to date with their upstream.

## 12. Dashboard (V5, Django — technical)

```bash
python dashboard/manage.py runserver 127.0.0.1:8000
```
Stories · Production Queue · Failed Jobs · Costs · Assets · YouTube · Quality · Jobs, and a story page with the checklist, video/thumbnail/scene preview, quality checks, history, manifest and buttons **Generate, Regenerate, Preview, Approve, Upload, Retry**. Actions run the CLI in background processes (logs in `logs/dashboard_jobs/`). No database of its own; binds to localhost; optional `DASHBOARD_TOKEN`.

## 12. Tests

```bash
pytest -m "not slow and not paid"   # fast: unit tests, ~15 s — run this while working
pytest                               # everything: + integration (whole app and end-to-end pipeline), ~8 min
ruff check src tests                 # lint (config in ../ruff.toml: real errors only)
```
Never calls paid APIs (mocks/fake transports). Everything under `tests/integration/` is marked `slow` automatically (`tests/conftest.py`).
CI (`../.github/workflows/ci.yml`) runs lint + the fast tests on every push and the full suite on `main` and on Mondays. The exact dependency
versions that pass are in `requirements.lock` (`pip install -r requirements.lock`); day-to-day development uses `requirements-dev.txt`.
State backup (`backup-state`, scheduled daily): see `docs/backup.md`.

Covers spreadsheet, schemas, hashes, prompts, duration/timeline, FFmpeg command builders, metadata, state machine, retry, budget, log redaction, safety, originality, OpenAI/ElevenLabs providers (fake HTTP), YouTube idempotency/recovery/quota/processing, and end-to-end runs with real FFmpeg: MVP to READY_TO_UPLOAD, idempotent rerun, partial failure, budget block, safety block, duration rewrite, human approval → STAGING upload → PUBLISHED without duplicates, DEV never uploads, batch with sheet write-back.

## 13. Project layout

```
config/            settings.yaml, prompts.yaml, styles.yaml, safety.yaml
input/             stories.xlsx
data/              database.sqlite, manifests/
assets/            music/, sfx/ (+ library.json licenses), fonts/, branding/
output/            stories/<id>/…, audio/, images/, videos/, thumbnails/ (browsable copies)
cache/             content-addressed generations
logs/              pipeline.log, errors.log
secrets/           OAuth token (git-ignored)
src/kids_story_factory/
  config.py models.py database.py logging_config.py cache.py utils.py main.py
  spreadsheet/ story/ visual/ audio/ video/ thumbnail/ youtube/ pipeline/ quality/ providers/
dashboard/         Django dashboard
tests/             unit/, integration/
```

## 14. Operational notes & roadmap

* ElevenLabs account limits matter: `dry-run` shows remaining characters vs. the batch estimate. Instant-cloned voices need a plan that allows them.
* Scale-out (V4+): the batch runner already caps parallel stories and per-provider concurrency; the next step is Celery/Redis workers and PostgreSQL (the `Database` class is the seam), S3/Azure/GCS storage for `output/`.
* Future: embeddings for originality, YouTube Analytics ingestion for topic suggestions (without copying top performers).
