"""Command line interface (sections 34, 35, 61).

    python -m kids_story_factory validate
    python -m kids_story_factory generate --story-id 001
    python -m kids_story_factory batch
    python -m kids_story_factory resume
    python -m kids_story_factory render --story-id 001
    python -m kids_story_factory quality --story-id 001
    python -m kids_story_factory upload --story-id 001
    python -m kids_story_factory status

Legacy form also works: python -m kids_story_factory.main --input input/stories.xlsx [--story-id 001] [--resume] [--dry-run]
"""

from __future__ import annotations

import argparse
import getpass
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from kids_story_factory import __version__
from kids_story_factory.config import Mode, Settings, load_settings, validate_api_keys
from kids_story_factory.logging_config import get_logger, register_secrets, setup_logging
from kids_story_factory.models import ContentType, StoryInput, StoryStatus

logger = get_logger("cli")
COMMANDS = ("init", "validate", "dry-run", "generate", "batch", "resume", "render", "quality", "approve", "upload",
            "status", "youtube-auth", "link-youtube", "thumbnail", "sheets-auth", "set-privacy", "voices", "assets", "sync-sheet", "costs",
            "standalone-add", "standalone-approve", "standalone-upload", "standalone-privacy", "lesson-import",
            "standalone-reels", "standalone-instagram-approve", "standalone-instagram", "instagram-auth",
            "instagram-status", "cloud-sync", "cloud-status", "cloud-restore", "backup-state", "youtube-info",
            "youtube-download")


# ----------------------------------------------------------------------------- helpers


def _print(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def parse_overrides(pairs: list[str] | None) -> dict[str, Any]:
    """--set story.max_duration_adjustments=1 --set openai.image_quality=medium  ->  nested dict."""
    import yaml

    result: dict[str, Any] = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise SystemExit(f"--set expects key.path=value, got {pair!r}")
        dotted, raw = pair.split("=", 1)
        node = result
        keys = dotted.strip().split(".")
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = yaml.safe_load(raw)
    return result


def _settings(args: argparse.Namespace) -> Settings:
    from kids_story_factory.config import deep_merge

    overrides = parse_overrides(getattr(args, "set", None))
    if args.no_sheet_write:
        overrides = deep_merge(overrides, {"pipeline": {"write_back_spreadsheet": False}})
    settings = load_settings(mode=args.mode, use_mocks=True if args.mock else None, overrides=overrides or None)
    register_secrets(settings.secrets.secret_values())
    setup_logging(settings.path(settings.paths.logs), level=args.log_level or settings.logging.level,
                  max_bytes=settings.logging.max_bytes, backup_count=settings.logging.backup_count)
    return settings


def _context(settings: Settings, args: argparse.Namespace, batch_id: str | None = None):  # type: ignore[no-untyped-def]
    from kids_story_factory.pipeline.context import ProductionContext

    ctx = ProductionContext.build(settings, batch_id=batch_id)
    ctx.extra["input_path"] = _input_ref(settings, args)
    return ctx


def _input_ref(settings: Settings, args: argparse.Namespace) -> str:
    """Local .xlsx path or Google Sheets URL (from --input or paths.input)."""
    from kids_story_factory.spreadsheet.source import is_google_sheet

    reference = getattr(args, "input", None) or settings.paths.input
    return reference if is_google_sheet(reference) else str(settings.path(reference))


def _load_sheet(settings: Settings, args: argparse.Namespace):  # type: ignore[no-untyped-def]
    """Every tab (kids stories and documentaries) validated together: story ids are unique across tabs."""
    from kids_story_factory.spreadsheet.workbook import load_validation

    return load_validation(settings, _input_ref(settings, args))


def _story_input(settings: Settings, args: argparse.Namespace, story_id: str, ctx: Any | None = None) -> StoryInput:
    """Prefer the current spreadsheet row; fall back to the manifest snapshot."""
    try:
        validation = _load_sheet(settings, args)
        for row in validation.rows:
            if row.story_id == story_id:
                if row.ok and row.story:
                    return row.story
                raise SystemExit(f"row for story {story_id} is invalid: {row.errors}")
    except FileNotFoundError:
        pass
    if ctx is not None:
        manifest = ctx.store.load(story_id)
        if manifest is not None:
            return StoryInput.model_validate(manifest.input)
    raise SystemExit(f"story_id {story_id} not found in the spreadsheet")


def _status_line(manifest: Any) -> str:
    error = f" [{manifest.error_code}] {manifest.error_message[:120]}" if manifest.error_code else ""
    return f"{manifest.story_id}: {manifest.status}{error}  cost=${manifest.cost.total_usd:.4f}"


# ----------------------------------------------------------------------------- commands


def cmd_init(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.audio.procedural import generate_default_assets
    from kids_story_factory.spreadsheet.reader import create_template
    from kids_story_factory.video.ffmpeg import resolve_tools

    for relative in (settings.paths.manifests, settings.paths.cache, settings.paths.logs, settings.paths.secrets,
                     "assets/music", "assets/sfx", "assets/fonts", "assets/branding", "output/stories", "output/audio",
                     "output/images", "output/videos", "output/thumbnails"):
        settings.path(relative).mkdir(parents=True, exist_ok=True)
    from kids_story_factory.spreadsheet.source import is_google_sheet

    reference = _input_ref(settings, args)
    if is_google_sheet(reference):
        _print(f"input is a Google Sheet ({reference}); authorize with: python -m kids_story_factory sheets-auth")
    elif not Path(reference).exists():
        create_template(Path(reference))
        _print(f"created spreadsheet template: {reference}")
    env_file = settings.root / ".env"
    if not env_file.exists() and (settings.root / ".env.example").exists():
        shutil.copyfile(settings.root / ".env.example", env_file)
        _print("created .env from .env.example (fill in your API keys)")
    created = generate_default_assets(resolve_tools(settings.ffmpeg_path, settings.ffprobe_path),
                                      settings.path(settings.paths.assets), force=args.force_assets)
    _print(f"procedural licensed assets: {created}")
    return 0


def cmd_validate(settings: Settings, args: argparse.Namespace) -> int:
    validation = _load_sheet(settings, args)
    for row in validation.rows:
        mark = "OK " if row.ok else "ERR"
        where = f"row {row.row_number}" if row.content_type is ContentType.KIDS else row.location
        _print(f"[{mark}] {where} story_id={row.story_id or '?'}")
        for error in row.errors:
            _print(f"      error: {error}")
        for warning in row.warnings:
            _print(f"      warning: {warning}")
    for column in validation.missing_columns:
        _print(f"missing required column: {column}")
    for warning in validation.tab_warnings:
        _print(f"note: {warning}")
    problems = validate_api_keys(settings)
    for problem in problems:
        _print(f"config: {problem}")
    ok = validation.ok and not problems
    _print(f"\n{len(validation.valid_stories)}/{len(validation.rows)} valid rows — {'VALID' if ok else 'INVALID'}")
    return 0 if ok else 1


def _check_keys_live(settings: Settings) -> list[str]:
    """Free, read-only endpoints only — never generates content."""
    import requests

    results = []
    if settings.providers.text == "openai" or settings.providers.image == "openai":
        key = settings.secrets.openai_api_key
        if key:
            response = requests.get("https://api.openai.com/v1/models", timeout=20,
                                    headers={"Authorization": f"Bearer {key.get_secret_value()}"})
            if response.status_code == 200:
                available = {m["id"] for m in response.json().get("data", [])}
                for model in {settings.openai.text_model, settings.openai.image_model, settings.openai.edit_model}:
                    results.append(f"openai model {model}: {'available' if model in available else 'NOT AVAILABLE'}")
            else:
                results.append(f"openai key check failed: HTTP {response.status_code}")
    if settings.providers.tts == "elevenlabs" and settings.secrets.elevenlabs_api_key:
        response = requests.get(f"{settings.elevenlabs.base_url}/v2/voices", params={"page_size": 100}, timeout=20,
                                headers={"xi-api-key": settings.secrets.elevenlabs_api_key.get_secret_value()})
        if response.status_code == 200:
            voices = {v["voice_id"]: v for v in response.json().get("voices", [])}
            voice = voices.get(settings.elevenlabs.voice_id)
            results.append(f"elevenlabs key: valid; default voice {'found (' + voice['name'] + ')' if voice else 'NOT FOUND'}")
        else:
            results.append(f"elevenlabs key check failed: HTTP {response.status_code}")
    return results


def _elevenlabs_quota(settings: Settings) -> tuple[int, int, str] | None:
    import requests

    try:
        response = requests.get(f"{settings.elevenlabs.base_url}/v1/user/subscription", timeout=20,
                                headers={"xi-api-key": settings.secrets.elevenlabs_api_key.get_secret_value()})  # type: ignore[union-attr]
    except requests.RequestException:
        return None
    if response.status_code != 200:
        return None
    data = response.json()
    limit = int(data.get("character_limit") or 0)
    return max(0, limit - int(data.get("character_count") or 0)), limit, str(data.get("tier", ""))


def cmd_dry_run(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.audio.mixer import AssetLibrary
    from kids_story_factory.story.planner import plan_story  # noqa: F401  (o dry-run também confere que o módulo importa)
    from kids_story_factory.story.prompts import PromptLibrary
    from kids_story_factory.video.ffmpeg import FFmpegError, resolve_tools
    from kids_story_factory.visual.visual_bible import StyleLibrary

    _print(f"Fábrica de Vídeos com IA {__version__} — DRY RUN (mode {settings.mode}, nothing is generated or published)")
    failures = 0
    try:
        prompts = PromptLibrary.load(settings.config_dir / "prompts.yaml")
        StyleLibrary.load(settings.config_dir / "styles.yaml")
        _print(f"config: settings/prompts/styles OK (prompt set {prompts.prompt_set_version})")
    except Exception as exc:  # noqa: BLE001
        _print(f"config: INVALID — {exc}")
        failures += 1
    try:
        tools = resolve_tools(settings.ffmpeg_path, settings.ffprobe_path)
        _print(f"ffmpeg: {tools.ffmpeg}")
    except FFmpegError as exc:
        _print(f"ffmpeg: {exc}")
        failures += 1
    for kind, library_path in (("music", settings.music.library), ("sfx", settings.sfx.library)):
        library = AssetLibrary.load(settings.path(library_path))
        _print(f"{kind} library: {len(library.commercial_assets())} licensed assets"
               + (f"; problems: {library.problems}" if library.problems else ""))
    problems = validate_api_keys(settings)
    for problem in problems:
        _print(f"api keys: {problem}")
    failures += len(problems)
    if not args.offline and not problems:
        try:
            for line in _check_keys_live(settings):
                _print(f"api keys: {line}")
                failures += "NOT" in line or "failed" in line
        except Exception as exc:  # noqa: BLE001
            _print(f"api keys: live check skipped ({type(exc).__name__})")

    validation = _load_sheet(settings, args)
    if not validation.ok:
        for line in validation.error_lines():
            _print(f"sheet: {line}")
        failures += 1
    from kids_story_factory.database import Database
    from kids_story_factory.estimates import estimate_story

    db = Database(settings.path(settings.paths.database))
    total = {"text_calls": 0, "images": 0, "tts_characters": 0, "usd": 0.0}
    _print("\nper story estimate (first pass, excluding cache hits and duration rewrites):")
    for story in validation.valid_stories:
        if args.story_id and story.story_id != args.story_id:
            continue
        est = estimate_story(story, settings, db)
        flag = "  ⚠ exceeds max_story_cost_usd" if est.exceeds_budget else ""
        _print(f"  {story.story_id}: {est.scene_count} scenes, ~{est.target_words} words, {est.images} images, "
               f"~{est.quota_characters} TTS quota chars, {est.text_calls} text calls → ~${est.usd:.2f}{flag}")
        total["text_calls"] += est.text_calls
        total["images"] += est.images
        total["tts_characters"] += est.quota_characters
        total["usd"] += est.usd
    _print(f"\nTOTAL: {total['text_calls']} text calls, {total['images']} images, {total['tts_characters']} TTS characters,"
           f" ~${total['usd']:.2f} (batch limit ${settings.budget.max_batch_cost_usd:.2f})")
    if not args.offline and settings.providers.tts == "elevenlabs" and settings.secrets.elevenlabs_api_key:
        quota = _elevenlabs_quota(settings)
        if quota is not None:
            remaining, limit, tier = quota
            _print(f"elevenlabs quota: {remaining}/{limit} characters left this period (tier {tier})")
            if total["tts_characters"] > remaining:
                _print("WARNING: estimated narration exceeds the remaining ElevenLabs characters — "
                       "stories will fail with HTTP 401/quota errors (process fewer stories or upgrade the plan)")
                failures += 1
    if total["usd"] > settings.budget.max_batch_cost_usd:
        _print("WARNING: estimate exceeds max_batch_cost_usd — the batch will stop with BUDGET_EXCEEDED")
    _print(f"upload: {'ENABLED' if settings.pipeline.enable_upload else 'disabled'}; approval: "
           f"{settings.pipeline.approval_mode}; default privacy: {settings.youtube.default_privacy}")
    _print("\nDRY RUN " + ("OK" if failures == 0 else f"found {failures} problem(s)"))
    return 0 if failures == 0 else 1


def cmd_generate(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    story = _story_input(settings, args, args.story_id, ctx)
    until = StoryStatus(args.until) if args.until else None
    orchestrator = PipelineOrchestrator(ctx)
    if getattr(args, "rewind_to", None):
        orchestrator.rewind(args.story_id, StoryStatus(args.rewind_to))
        _print(f"story {args.story_id} rewound to {args.rewind_to}; later stages re-run, valid artifacts are reused")
    manifest = orchestrator.run_story(story, until=until, upload=args.upload or None,
                                      force_reupload=getattr(args, "force_reupload", False))
    _print(_status_line(manifest))
    return 0 if manifest.status not in (StoryStatus.FAILED, StoryStatus.BLOCKED, StoryStatus.RETRY_PENDING) else 2


def cmd_batch(settings: Settings, args: argparse.Namespace, resume_only: bool = False) -> int:
    from kids_story_factory.pipeline.batch import BatchRunner, new_batch_id

    validation = _load_sheet(settings, args)
    for line in validation.error_lines():
        _print(f"skipping invalid row — {line}")
    stories = validation.valid_stories
    if getattr(args, "story_id", None):
        stories = [s for s in stories if s.story_id == args.story_id]
    if getattr(args, "content_type", None):
        stories = [s for s in stories if s.content_type.value == args.content_type]
    ctx = _context(settings, args, batch_id=new_batch_id())
    report = BatchRunner(ctx).run(stories, until=StoryStatus(args.until) if args.until else None,
                                  resume_only=resume_only, include_blocked=args.include_blocked)
    for story_id, status in sorted(report.results.items()):
        _print(f"  {story_id}: {status}")
    for story_id, reason in sorted(report.skipped.items()):
        _print(f"  {story_id}: skipped — {reason}")
    _print(f"batch {report.batch_id}: {report.counts()} cost=${report.cost_usd:.4f}"
           + (f" STOPPED: {report.stopped_reason}" if report.stopped_reason else ""))
    failed = any(s.startswith(("FAILED", "BLOCKED", "RETRY_PENDING")) for s in report.results.values())
    return 2 if failed or report.stopped_reason else 0


def cmd_render(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    orchestrator = PipelineOrchestrator(ctx)
    orchestrator.rewind_for_render(args.story_id, force=args.force)
    story = _story_input(settings, args, args.story_id, ctx)
    manifest = orchestrator.run_story(story, until=StoryStatus.QUALITY_CHECKED)
    _print(_status_line(manifest))
    _print(f"video: {manifest.video.path}")
    return 0 if manifest.status not in (StoryStatus.FAILED, StoryStatus.BLOCKED, StoryStatus.RETRY_PENDING) else 2


def cmd_quality(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    orchestrator = PipelineOrchestrator(ctx)
    orchestrator.rewind_for_quality(args.story_id)
    story = _story_input(settings, args, args.story_id, ctx)
    manifest = orchestrator.run_story(story, until=StoryStatus.QUALITY_CHECKED)
    for check in manifest.quality.checks:
        _print(f"  {check.check_type:<22} {check.status:<5} score={check.score:.2f}"
               + (f"  {check.details.get('errors')}" if check.details.get("errors") else ""))
    _print(f"quality score {manifest.quality.score} passed={manifest.quality.passed}")
    return 0 if manifest.quality.passed else 2


def cmd_approve(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    manifest = PipelineOrchestrator(ctx).approve(args.story_id, by=args.by or getpass.getuser(), notes=args.notes or "",
                                                 script=args.script)
    _print(f"approved: {_status_line(manifest)} — run 'generate --story-id {args.story_id}' to continue")
    return 0


def cmd_sheets_auth(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.google_auth import load_google_credentials
    from kids_story_factory.spreadsheet.source import is_google_sheet
    from kids_story_factory.spreadsheet.workbook import read_tabs

    cfg = settings.google_sheets
    load_google_credentials(settings, token_path=settings.path(cfg.token_path), scopes=cfg.scopes, interactive=True,
                            auth_command="sheets-auth")
    _print(f"Google Sheets authorized; token stored at {cfg.token_path} (git-ignored)")
    reference = _input_ref(settings, args)
    if is_google_sheet(reference):
        for tab in read_tabs(settings, reference):
            if tab.data is None:
                _print(f"tab '{tab.profile.worksheet}': not found (no {tab.profile.label_plural.lower()} yet)")
                continue
            _print(f"tab '{tab.data.worksheet}' OK: {len(tab.data.rows)} rows, columns: {', '.join(tab.data.headers)}")
            missing = tab.data.missing_required_columns()
            if missing:
                _print(f"missing required columns: {missing}")
    return 0


def cmd_thumbnail(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    manifest = PipelineOrchestrator(ctx).regenerate_thumbnail(args.story_id, force=not args.reuse,
                                                              set_on_youtube=args.set_on_youtube)
    report = manifest.thumbnail.validation.get("title_check", {})
    _print(f"thumbnail: {manifest.thumbnail.path} (source {manifest.thumbnail.source})")
    for attempt in report.get("attempts", []):
        _print(f"  attempt {attempt.get('attempt')}: accepted={attempt.get('accepted')} "
               f"read={attempt.get('text_found')!r} issues={attempt.get('spelling_issues')} "
               f"characters={attempt.get('character_issues') or 'ok'} {attempt.get('error', '')}")
    if report.get("fallback"):
        _print(f"  fallback used: {report['fallback']}")
    if args.set_on_youtube:
        _print(f"  updated on YouTube: {manifest.youtube.url}")
    return 0


def cmd_set_privacy(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    manifest = PipelineOrchestrator(ctx).set_youtube_privacy(args.story_id, args.privacy,
                                                             by=args.by or getpass.getuser())
    _print(f"{manifest.story_id}: YouTube video {manifest.youtube.video_id} is now {manifest.youtube.privacy_status} "
           f"→ {manifest.youtube.url}")
    return 0


def cmd_link_youtube(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    manifest = PipelineOrchestrator(ctx).link_existing_upload(args.story_id, args.video_id,
                                                              by=args.by or getpass.getuser())
    _print(f"linked: {_status_line(manifest)} → {manifest.youtube.url} ({manifest.youtube.privacy_status}, "
           f"processing {manifest.youtube.processing_status})")
    return 0


def cmd_upload(settings: Settings, args: argparse.Namespace) -> int:
    if not settings.pipeline.enable_upload or settings.mode is Mode.DEV:
        _print("upload is disabled: set pipeline.enable_upload: true and use --mode STAGING or PRODUCTION")
        return 1
    args.upload = True
    args.until = None
    return cmd_generate(settings, args)


def cmd_standalone_add(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore

    record = StandaloneStore(settings).create(
        Path(args.file), title=args.title, description=args.description or "",
        tags=[t for t in (args.tags or "").split(",") if t.strip()], category_id=args.category,
        made_for_kids=args.made_for_kids, contains_synthetic_media=args.synthetic,
        thumbnail=Path(args.thumbnail) if args.thumbnail else None, by=args.by or getpass.getuser(),
        footer=args.footer or "", no_service_cta=args.no_service_cta)
    _print(f"{record.id}: registered '{record.title}' ({record.duration_seconds:.0f}s, {record.width}x{record.height})")
    return 0


def cmd_lesson_import(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore, import_lesson

    record = import_lesson(settings, StandaloneStore(settings), Path(args.folder), by=args.by or getpass.getuser())
    _print(f"{record.id}: lesson '{record.title}' ready for review ({record.duration_seconds:.0f}s, "
           f"{len(record.chapters)} chapters) → {record.video_file}")
    return 0


def cmd_standalone_approve(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore, approve

    record = approve(StandaloneStore(settings), args.standalone_id, by=args.by or getpass.getuser())
    _print(f"{record.id}: approved by {record.approved_by}")
    return 0


def cmd_standalone_upload(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore, upload

    if not settings.pipeline.enable_upload or settings.mode is Mode.DEV:
        _print("upload is disabled: set pipeline.enable_upload: true and use --mode STAGING or PRODUCTION")
        return 1
    record = upload(_context(settings, args), StandaloneStore(settings), args.standalone_id,
                    force_reupload=args.force_reupload)
    _print(f"{record.id}: YouTube video {record.video_id} ({record.privacy_status}) → {record.url}")
    return 0


def cmd_standalone_privacy(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore, set_privacy

    record = set_privacy(_context(settings, args), StandaloneStore(settings), args.standalone_id, args.privacy,
                         by=args.by or getpass.getuser())
    _print(f"{record.id}: YouTube video {record.video_id} is now {record.privacy_status} → {record.url}")
    return 0


def cmd_standalone_reels(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore, set_instagram_text, set_reels

    store, by = StandaloneStore(settings), args.by or getpass.getuser()
    record = store.require(args.standalone_id)
    if args.file:
        record = set_reels(store, args.standalone_id, Path(args.file), by=by)
    caption = Path(args.caption_file).read_text(encoding="utf-8") if args.caption_file else args.caption
    if caption is not None or args.cover_seconds is not None:
        record = set_instagram_text(
            store, args.standalone_id, by=by,
            caption=record.instagram_caption if caption is None else caption,
            cover_seconds=record.instagram_cover_seconds if args.cover_seconds is None else args.cover_seconds)
    shape = f"{record.reels_width}x{record.reels_height}" if record.reels_file else "the main video"
    _print(f"{record.id}: Instagram uses {shape}; caption has {len(record.instagram_caption)} characters")
    return 0


def cmd_standalone_instagram_approve(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore, approve_instagram

    record = approve_instagram(StandaloneStore(settings), args.standalone_id, by=args.by or getpass.getuser())
    _print(f"{record.id}: approved for Instagram by {record.instagram_approved_by}")
    return 0


def cmd_standalone_instagram(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.standalone import StandaloneStore, publish_instagram

    if not settings.pipeline.enable_upload or settings.mode is Mode.DEV:
        _print("publishing is disabled: set pipeline.enable_upload: true and use --mode STAGING or PRODUCTION")
        return 1
    record = publish_instagram(_context(settings, args), StandaloneStore(settings), args.standalone_id)
    _print(f"{record.id}: Instagram Reel {record.instagram_media_id} → {record.instagram_url}")
    return 0


def cmd_instagram_auth(settings: Settings, args: argparse.Namespace) -> int:
    """The token never comes in the command line (it would end up in logs and process lists)."""
    import os

    from kids_story_factory.instagram_auth import InstagramAuthError, connect, forget_token

    if args.forget:
        _print("Instagram disconnected" if forget_token(settings) else "Instagram was not connected")
        return 0
    token = (Path(args.token_file).read_text(encoding="utf-8") if args.token_file
             else os.environ.get("INSTAGRAM_ACCESS_TOKEN", "")).strip()
    if not token:
        _print("give the token with --token-file <path> or in the INSTAGRAM_ACCESS_TOKEN environment variable")
        return 1
    try:
        saved = connect(settings, token)
    except InstagramAuthError as exc:
        _print(f"error: {exc}")
        return 1
    days = saved.days_left()
    validity = "does not expire" if days is None else f"expires in {days:.0f} days"
    _print(f"Instagram connected to @{saved.username} (page {saved.page_name}); token {validity}; "
           f"stored at {settings.instagram.token_path} (git-ignored)")
    return 0


def cmd_instagram_status(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.instagram_auth import load_token
    from kids_story_factory.providers.factory import ProviderRegistry

    if settings.providers.instagram != "mock" and load_token(settings) is None:
        _print("Instagram not connected (run: instagram-auth)")
        return 1
    provider = ProviderRegistry(settings).instagram
    account, quota = provider.account(), provider.publishing_quota()
    _print(f"connected to @{account['username']}; published through the API in the last 24 hours: "
           f"{quota['used']} of {quota['total']}")
    return 0


def cmd_cloud_sync(settings: Settings, args: argparse.Namespace) -> int:
    """Send finished videos to the cloud archive. --soft never fails the task it runs after."""
    from kids_story_factory.cloud import Archive, CloudError

    archive = Archive(settings)
    if not archive.enabled:
        _print("cloud: archive is switched off (cloud.provider: none)")
        return 0
    try:
        if args.story_id:
            report = archive.sync_story(args.story_id)
        elif args.standalone_id:
            report = archive.sync_standalone(args.standalone_id)
        elif args.download_id:
            report = archive.sync_download(args.download_id)
        else:
            report = archive.sync_all()
    except CloudError as exc:
        _print(f"{'warning' if args.soft else 'error'}: cloud: {exc}")
        return 0 if args.soft else 2
    if report.ok and not (args.story_id or args.standalone_id or args.download_id or args.keep_cache):
        report.merge(archive.clear_derived())
    _print(f"cloud: {report.summary()}")
    for blob in report.uploaded:
        _print(f"  + {blob}")
    for name in report.removed:
        _print(f"  - {name} (fora deste computador)")
    for blob, reason in report.failed.items():
        _print(f"{'warning' if args.soft else 'error'}: cloud: {blob}: {reason}")
    return 0 if report.ok or args.soft else 2


def cmd_cloud_status(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory import cloud
    from kids_story_factory.downloads import DownloadStore
    from kids_story_factory.standalone import StandaloneStore

    ok, detail = cloud.check(settings)
    _print(f"cloud: {detail}")
    store, downloads = StandaloneStore(settings), DownloadStore(settings)
    groups = [(story_id, cloud.story_items(settings, story_id)) for story_id in cloud.story_ids(settings)]
    groups += [(record.id, cloud.standalone_items(store, record)) for record in store.list()]
    groups += [(record.id, cloud.download_items(downloads, record)) for record in downloads.list()]
    for key, items in groups:
        status = cloud.status_of(settings, items)
        _print(f"  {key}: {'saved' if status.saved else 'NOT SAVED'} ({status.files} files) {status.uploaded_at}"
               + (" [video on this computer]" if status.local else ""))
    local = cloud.Archive(settings).local_videos()
    _print(f"video files on this computer: {len(local)}" + "".join(f"\n  {path}" for path in local[:40]))
    return 0 if ok else 2


def cmd_backup_state(settings: Settings, args: argparse.Namespace) -> int:
    """Back up the app state (database, job queue, cloud index) to data/backups/auto and to the cloud archive."""
    from kids_story_factory import backup

    try:
        report = backup.executar(settings, nuvem=not args.no_cloud, manter_local=args.keep)
    except backup.BackupError as exc:
        _print(f"backup FAILED: {exc}")
        return 1
    _print(f"backup saved: {report.arquivo} ({report.bytes / 1024:.0f} KB, {report.arquivos} files)")
    if report.na_nuvem:
        _print(f"cloud: copied and verified as {report.blob}")
    elif args.no_cloud:
        _print("cloud: skipped (--no-cloud); this copy exists only on this computer")
    else:
        _print(f"cloud: NOT saved — {report.nuvem_erro}. The local copy is kept; run again when the cloud is reachable.")
    if report.apagados:
        _print(f"removed {len(report.apagados)} older local backup(s); keeping the {args.keep} newest")
    return 0 if (report.na_nuvem or args.no_cloud) else 2


def cmd_cloud_restore(settings: Settings, args: argparse.Namespace) -> int:
    """Bring back from the cloud the files of a video that are missing on this computer."""
    from kids_story_factory.cloud import Archive, CloudError

    archive = Archive(settings)
    if not archive.enabled and args.soft:
        return 0
    try:
        if args.story_id:
            restored = archive.restore_story(args.story_id)
        elif args.download_id:
            restored = archive.restore_download(args.download_id)
        elif args.extra:
            restored = archive.restore_extra(args.extra)
        else:
            restored = archive.restore_standalone(args.standalone_id)
    except CloudError as exc:
        _print(f"{'warning' if args.soft else 'error'}: cloud: {exc}")
        return 0 if args.soft else 2
    _print(f"cloud: {len(restored)} file(s) restored" + "".join(f"\n  + {blob}" for blob in restored))
    return 0


def cmd_youtube_info(settings: Settings, args: argparse.Namespace) -> int:
    """What a YouTube video offers (nothing is downloaded)."""
    from kids_story_factory.downloads import DownloadError, fetch_info

    try:
        info = fetch_info(settings, args.url)
    except DownloadError as exc:
        _print(f"error: {exc}")
        return 1
    _print(f"{info.video_id}: {info.title} — {info.channel}, {info.duration / 60:.1f} min"
           + (f", licence: {info.license}" if info.license else ""))
    for option in info.options:
        size = f"~{option.size_bytes / 1024 / 1024:.0f} MB" if option.size_bytes else "size unknown"
        _print(f"  {option.label} ({option.fps} fps): {size}   [--height {option.height}]")
    _print(f"  audio only (MP3): ~{info.audio_size_bytes / 1024 / 1024:.0f} MB")
    return 0


def cmd_youtube_download(settings: Settings, args: argparse.Namespace) -> int:
    """Save a YouTube video (--height) or only its sound (--audio-only) in the downloads library."""
    from kids_story_factory.downloads import DownloadError, DownloadStore, download

    try:
        height = None if args.audio_only else args.height or settings.downloads.default_height
        record, new = download(settings, DownloadStore(settings), args.url, height=height, by=args.by or getpass.getuser())
    except DownloadError as exc:
        _print(f"error: {exc}")
        return 1
    size = f"{record.size_bytes / 1024 / 1024:.0f} MB"
    _print(f"{record.id}: {'saved' if new else 'was already saved'} '{record.title}' ({record.quality}, {size})")
    return 0


def cmd_status(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.database import Database
    from kids_story_factory.pipeline.checkpoints import ManifestStore

    store = ManifestStore(settings)
    if args.story_id:
        manifest = store.load(args.story_id)
        if manifest is None:
            _print(f"story {args.story_id} not started")
            return 1
        if args.json:
            _print(json.dumps(manifest.model_dump(mode="json"), indent=2, ensure_ascii=False))
            return 0
        from kids_story_factory.pipeline import stages

        def mark(status: StoryStatus) -> str:
            return "✓" if stages.reached(stages.resume_point(manifest), status) else "·"

        _print(f"Story {manifest.story_id} — {manifest.title}")
        _print("-" * 60)
        _print(f"Status: {manifest.status}" + (f" ({manifest.error_code})" if manifest.error_code else ""))
        rows = [("Script", StoryStatus.SCRIPT_APPROVED), ("Characters", StoryStatus.VISUAL_BIBLE_CREATED),
                ("Audio", StoryStatus.AUDIO_GENERATED), ("Images", StoryStatus.IMAGES_GENERATED),
                ("Video", StoryStatus.VIDEO_RENDERED), ("Thumbnail", StoryStatus.THUMBNAIL_GENERATED),
                ("Quality", StoryStatus.QUALITY_CHECKED)]
        for label, status in rows:
            _print(f"{label:<12} {mark(status)}")
        youtube = manifest.youtube
        _print(f"{'YouTube':<12} {youtube.video_id + ' ' + (youtube.processing_status or '') if youtube.video_id else 'pending'}")
        _print(f"Approval     {'approved by ' + manifest.approval.approved_by if manifest.approval.approved else 'pending'}")
        _print(f"Cost         ${manifest.cost.total_usd:.4f}")
        if manifest.error_message:
            _print(f"Error        {manifest.error_message}")
        if manifest.video.path:
            _print(f"Video        {manifest.video.path} ({manifest.video.duration_seconds}s)")
        return 0
    db = Database(settings.path(settings.paths.database))
    stories = db.list_stories()
    if args.json:
        _print(json.dumps(stories, indent=2, ensure_ascii=False, default=str))
        return 0
    if not stories:
        _print("no stories processed yet")
        return 0
    _print(f"{'story_id':<10} {'status':<22} {'error':<24} {'cost':>9}  video / youtube")
    for row in stories:
        target = row.get("youtube_url") or row.get("video_path") or ""
        _print(f"{row['story_id']:<10} {row['status']:<22} {(row.get('error_code') or ''):<24} "
               f"${row.get('estimated_cost') or 0:>8.4f}  {target}")
    _print(f"\n{db.status_counts()}")
    return 0


def cmd_youtube_auth(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.youtube.auth import load_credentials

    load_credentials(settings, interactive=True)
    _print(f"YouTube authorized; token stored at {settings.youtube.token_path} (git-ignored)")
    return 0


def cmd_voices(settings: Settings, args: argparse.Namespace) -> int:
    import requests

    key = settings.secrets.elevenlabs_api_key
    if not key:
        _print("ELEVENLABS_API_KEY is not set")
        return 1
    response = requests.get(f"{settings.elevenlabs.base_url}/v2/voices", params={"page_size": 100}, timeout=30,
                            headers={"xi-api-key": key.get_secret_value()})
    if response.status_code != 200:
        _print(f"ElevenLabs voices request failed: HTTP {response.status_code}")
        return 1
    for voice in response.json().get("voices", []):
        labels = voice.get("labels") or {}
        default = " (default)" if voice["voice_id"] == settings.elevenlabs.voice_id else ""
        _print(f"{voice['voice_id']}  {voice.get('name')}  [{voice.get('category')}] "
               f"{labels.get('language', '')} {labels.get('gender', '')} {labels.get('age', '')}{default}")
    return 0


def cmd_assets(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.audio.procedural import generate_default_assets
    from kids_story_factory.video.ffmpeg import resolve_tools

    created = generate_default_assets(resolve_tools(settings.ffmpeg_path, settings.ffprobe_path),
                                      settings.path(settings.paths.assets), force=args.force_assets)
    _print(f"generated: {created}")
    return 0


def cmd_sync_sheet(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    ctx = _context(settings, args)
    manifests = [m for m in (ctx.store.load(i) for i in ctx.store.list_ids()) if m is not None]
    ok = PipelineOrchestrator(ctx).sync_sheet(manifests)
    _print(f"spreadsheet {'updated' if ok else 'NOT updated (file missing or locked)'} for {len(manifests)} stories")
    return 0 if ok else 1


def cmd_costs(settings: Settings, args: argparse.Namespace) -> int:
    from kids_story_factory.database import Database

    db = Database(settings.path(settings.paths.database))
    for row in db._query("SELECT estimated, COALESCE(SUM(cost_usd),0) AS usd FROM api_usage GROUP BY estimated"):
        label = "estimated from configured prices" if row["estimated"] else "computed from real usage reported by APIs"
        _print(f"{label}: ${row['usd']:.4f}")
    total = 0.0
    for row in db.cost_summary():
        total += row["cost_usd"] or 0
        _print(f"{row['provider']:<12} {row['model'] or '':<28} calls={row['calls']:<5} cached={row['cached_calls']:<5} "
               f"units={row['units'] or 0:<10.0f} ${row['cost_usd'] or 0:.4f}")
    _print(f"TOTAL ${total:.4f}")
    if args.audit or args.openai_billing:
        from kids_story_factory.billing import audit

        report = audit(settings, db, apply=args.apply)
        _print(f"\nAUDIT (period since {report['period_start']}):")
        el = report.get("elevenlabs", {})
        if "error" in el:
            _print(f"  ElevenLabs: unavailable — {el['error']}")
        else:
            _print(f"  ElevenLabs billed ${el['billed_usd']:.6f} for {el['credits']:.0f} credits "
                   f"(${el['usd_per_1k_credits']:.6f}/1k); outside pipeline {el['credits_outside_pipeline']} credits "
                   f"= ${el['usd_outside_pipeline']:.6f}")
            if el.get("applied"):
                _print(f"  -> app ElevenLabs costs rewritten from provider data: {el['applied']}")
        oa = report.get("openai", {})
        if "error" in oa:
            _print(f"  OpenAI: unavailable — {oa['error']}")
        else:
            _print(f"  OpenAI project {oa['project_id']} billed ${oa['billed_usd']:.6f} "
                   f"(app had recorded ${oa['recorded_usd']:.6f})")
            for story_id, usd in oa["per_story_usd"].items():
                _print(f"    story {story_id}: ${usd:.6f} ({oa['per_story_requests'].get(story_id, 0)} requests)")
            _print(f"    outside pipeline: ${oa['usd_outside_pipeline']:.6f} {oa['outside_rows']}")
            if oa.get("applied"):
                _print(f"  -> app OpenAI costs rewritten from provider data ({oa['applied']['rows_updated']} rows)")
        _print(f"  saved: {report['saved_to']}")
    return 0


# ----------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--mode", choices=[m.value for m in Mode], help="override KSF_MODE")
    common.add_argument("--mock", action="store_true", help="use offline mock providers (no API calls, no cost)")
    common.add_argument("--input", help="spreadsheet path (default: paths.input)")
    common.add_argument("--log-level", help="DEBUG, INFO, WARNING...")
    common.add_argument("--no-sheet-write", action="store_true", help="do not write status back to the spreadsheet")
    common.add_argument("--set", action="append", metavar="KEY=VALUE",
                        help="override a setting for this run, e.g. --set openai.image_quality=medium (repeatable)")

    parser = argparse.ArgumentParser(prog="kids_story_factory", description="Fábrica de Vídeos com IA", parents=[common])
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=help_text, parents=[common])

    p = add("init", "create folders, spreadsheet template, .env and procedural licensed audio")
    p.add_argument("--force-assets", action="store_true")
    add("validate", "validate spreadsheet, configuration and API keys presence")
    p = add("dry-run", "validate everything and estimate generations/costs without generating")
    p.add_argument("--story-id")
    p.add_argument("--offline", action="store_true", help="skip live (free, read-only) API key checks")
    for name, text in (("generate", "produce one story"), ("upload", "upload one approved story")):
        p = add(name, text)
        p.add_argument("--story-id", required=True)
        p.add_argument("--until", choices=[s.value for s in StoryStatus])
        p.add_argument("--upload", action="store_true", help="upload after approval (requires enable_upload)")
        p.add_argument("--rewind-to", choices=[s.value for s in StoryStatus if s.value in {
            "PENDING", "VALIDATED", "SCRIPT_APPROVED", "VISUAL_BIBLE_CREATED", "AUDIO_GENERATED", "IMAGES_GENERATED",
            "VIDEO_RENDERED", "THUMBNAIL_GENERATED"}],
                       help="go back to a checkpoint first, e.g. VISUAL_BIBLE_CREATED to redo narration after a voice change")
        p.add_argument("--force-reupload", action="store_true",
                       help="after an interrupted upload whose result is unknown, allow a new upload")
    for name, text in (("batch", "process all PENDING / in-progress rows"), ("resume", "continue from checkpoints")):
        p = add(name, text)
        p.add_argument("--story-id")
        p.add_argument("--until", choices=[s.value for s in StoryStatus])
        p.add_argument("--include-blocked", action="store_true")
        p.add_argument("--content-type", choices=[c.value for c in ContentType],
                       help="only this tab's rows (KIDS = kids stories, DOCUMENTARY = documentaries)")
    p = add("render", "re-render video (reuses valid clips/assets unless --force)")
    p.add_argument("--story-id", required=True)
    p.add_argument("--force", action="store_true")
    p = add("quality", "run the quality gate again")
    p.add_argument("--story-id", required=True)
    p = add("approve", "human approval (publication by default, --script for the script gate)")
    p.add_argument("--story-id", required=True)
    p.add_argument("--script", action="store_true")
    p.add_argument("--by")
    p.add_argument("--notes")
    p = add("status", "show pipeline status")
    p.add_argument("--story-id")
    p.add_argument("--json", action="store_true")
    add("youtube-auth", "run the OAuth consent flow and store the token in secrets/")
    p = add("set-privacy", "change the YouTube visibility of a story's video (private | unlisted | public)")
    p.add_argument("--story-id", required=True)
    p.add_argument("--privacy", required=True, choices=["private", "unlisted", "public"])
    p.add_argument("--by")
    add("sheets-auth","authorize Google Sheets access (input spreadsheet) and test reading it")
    p = add("thumbnail", "regenerate only the thumbnail (AI title lettering + proofreading); status unchanged")
    p.add_argument("--story-id", required=True)
    p.add_argument("--reuse", action="store_true", help="reuse the current thumbnail if its inputs did not change")
    p.add_argument("--set-on-youtube", action="store_true", help="also replace the thumbnail of the linked video")
    p = add("link-youtube", "register a video uploaded manually so the pipeline never uploads that story again")
    p.add_argument("--story-id", required=True)
    p.add_argument("--video-id", required=True)
    p.add_argument("--by")
    add("voices", "list ElevenLabs voices available to the API key")
    p = add("assets", "(re)generate procedural licensed music and SFX")
    p.add_argument("--force-assets", action="store_true")
    add("sync-sheet", "write statuses from manifests back to the spreadsheet")
    p = add("costs", "API costs by provider/model (measured where APIs report usage)")
    p.add_argument("--openai-billing", action="store_true", help="alias of --audit")
    p.add_argument("--audit", action="store_true", help="compare with amounts billed by ElevenLabs/OpenAI APIs")
    p.add_argument("--apply", action="store_true", help="with --audit: rewrite app costs from provider billing data")
    p.add_argument("--days", type=int, default=7)
    p = add("standalone-add", "register a finished video made outside the factory (vídeo avulso)")
    p.add_argument("--file", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--description")
    p.add_argument("--tags", help="comma-separated")
    p.add_argument("--category", default="22", help="YouTube category id (22 people & blogs, 17 sports...)")
    p.add_argument("--made-for-kids", action="store_true")
    p.add_argument("--synthetic", action="store_true", help="declare realistic AI-generated/altered content")
    p.add_argument("--thumbnail")
    p.add_argument("--footer", help="fixed text appended to the YouTube description (e.g. the like/subscribe invitation)")
    p.add_argument("--no-service-cta", action="store_true",
                   help="electoral/children/family content: the Instagram caption never gets the service line")
    p.add_argument("--by")
    p = add("lesson-import", "bring a finished technical lesson package (<lesson>/edit/publicar) in for review")
    p.add_argument("--folder", required=True, help="the lesson folder, e.g. ../aulas/2026-09-29_minha-aula")
    p.add_argument("--by")
    p = add("standalone-approve", "approve a standalone video for upload")
    p.add_argument("--standalone-id", required=True)
    p.add_argument("--by")
    p = add("standalone-upload", "upload an approved standalone video (always private first)")
    p.add_argument("--standalone-id", required=True)
    p.add_argument("--force-reupload", action="store_true",
                   help="after an interrupted upload whose result is unknown, allow a new upload")
    p = add("standalone-privacy", "change the YouTube visibility of a standalone video")
    p.add_argument("--standalone-id", required=True)
    p.add_argument("--privacy", required=True, choices=["private", "unlisted", "public"])
    p.add_argument("--by")
    p = add("standalone-reels", "attach the vertical version and the caption a standalone video uses on Instagram")
    p.add_argument("--standalone-id", required=True)
    p.add_argument("--file", help="vertical (9:16) MP4/MOV; without it the main video is posted")
    p.add_argument("--caption")
    p.add_argument("--caption-file", help="UTF-8 text file with the caption")
    p.add_argument("--cover-seconds", type=float, help="second of the video used as the cover")
    p.add_argument("--by")
    p = add("standalone-instagram-approve", "approve a standalone video for Instagram")
    p.add_argument("--standalone-id", required=True)
    p.add_argument("--by")
    p = add("standalone-instagram", "publish an approved standalone video as an Instagram Reel (public at once)")
    p.add_argument("--standalone-id", required=True)
    p = add("instagram-auth", "connect the Instagram profile (token from --token-file or INSTAGRAM_ACCESS_TOKEN)")
    p.add_argument("--token-file")
    p.add_argument("--forget", action="store_true", help="remove the stored token")
    add("instagram-status", "show the connected Instagram profile and the 24-hour publishing count")
    p = add("cloud-sync", "send finished videos to the cloud archive (everything, or one story / standalone video)")
    target = p.add_mutually_exclusive_group()
    target.add_argument("--story-id")
    target.add_argument("--standalone-id")
    target.add_argument("--download-id", help="a saved YouTube download, e.g. YT001")
    p.add_argument("--soft", action="store_true", help="report problems as warnings and exit 0 (runs after other tasks)")
    p.add_argument("--keep-cache", action="store_true", help="do not empty the render caches (after a failed task)")
    add("cloud-status", "show what is saved in the cloud archive and whether it is reachable")
    p = add("backup-state", "back up the app state (database, job queue, cloud index) locally and to the cloud archive")
    p.add_argument("--no-cloud", action="store_true", help="only keep the copy on this computer")
    p.add_argument("--keep", type=int, default=14, help="how many local backups to keep (default 14)")
    p = add("cloud-restore", "download from the cloud archive the files of a video missing on this computer")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--story-id")
    target.add_argument("--standalone-id")
    target.add_argument("--download-id", help="a saved YouTube download, e.g. YT001")
    target.add_argument("--extra", help="a cloud folder of files rendered outside the app, e.g. clipes/meu-clipe")
    p.add_argument("--soft", action="store_true", help="report problems as warnings and exit 0 (runs before other tasks)")
    p = add("youtube-info", "show what a YouTube video offers: title, channel, length, qualities and sizes (no download)")
    p.add_argument("--url", required=True)
    p = add("youtube-download", "save a YouTube video (or only its sound) in the downloads library, to use later")
    p.add_argument("--url", required=True)
    quality = p.add_mutually_exclusive_group()
    quality.add_argument("--height", type=int, help="picture height, e.g. 720 or 1080 (default: downloads.default_height)")
    quality.add_argument("--audio-only", action="store_true", help="only the sound, as MP3")
    p.add_argument("--by")
    return parser


def translate_legacy(argv: list[str]) -> list[str]:
    """--input/--story-id/--resume/--dry-run flags (section 34/35) -> subcommands."""
    legacy = argparse.ArgumentParser(add_help=False)
    legacy.add_argument("--input")
    legacy.add_argument("--story-id")
    legacy.add_argument("--resume", action="store_true")
    legacy.add_argument("--dry-run", action="store_true")
    known, rest = legacy.parse_known_args(argv)
    if known.dry_run:
        command = ["dry-run"]
    elif known.resume:
        command = ["resume"]
    elif known.story_id:
        command = ["generate"]
    else:
        command = ["batch"]
    if known.story_id:
        command += ["--story-id", known.story_id]
    if known.input:
        command += ["--input", known.input]
    return command + rest


HANDLERS = {
    "init": cmd_init, "validate": cmd_validate, "dry-run": cmd_dry_run, "generate": cmd_generate,
    "batch": cmd_batch, "resume": lambda s, a: cmd_batch(s, a, resume_only=True), "render": cmd_render,
    "quality": cmd_quality, "approve": cmd_approve, "upload": cmd_upload, "status": cmd_status,
    "youtube-auth": cmd_youtube_auth, "link-youtube": cmd_link_youtube, "thumbnail": cmd_thumbnail,
    "sheets-auth": cmd_sheets_auth, "set-privacy": cmd_set_privacy, "voices": cmd_voices, "assets": cmd_assets, "sync-sheet": cmd_sync_sheet,
    "costs": cmd_costs, "standalone-add": cmd_standalone_add, "standalone-approve": cmd_standalone_approve,
    "standalone-upload": cmd_standalone_upload, "standalone-privacy": cmd_standalone_privacy,
    "lesson-import": cmd_lesson_import, "standalone-reels": cmd_standalone_reels,
    "standalone-instagram-approve": cmd_standalone_instagram_approve,
    "standalone-instagram": cmd_standalone_instagram, "instagram-auth": cmd_instagram_auth,
    "instagram-status": cmd_instagram_status, "cloud-sync": cmd_cloud_sync, "cloud-status": cmd_cloud_status,
    "cloud-restore": cmd_cloud_restore, "backup-state": cmd_backup_state, "youtube-info": cmd_youtube_info,
    "youtube-download": cmd_youtube_download,
}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")
                    and not any(a in COMMANDS for a in argv)):
        argv = translate_legacy(argv)
    args = build_parser().parse_args(argv)
    try:
        settings = _settings(args)
        return HANDLERS[args.command](settings, args)
    except KeyboardInterrupt:
        _print("interrupted — progress is checkpointed; run 'resume' to continue")
        return 130
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - top-level safety net with a clean message
        logger.exception("command failed")
        _print(f"error: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
