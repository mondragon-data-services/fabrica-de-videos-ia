"""End-to-end pipeline with mock providers and real FFmpeg (tiny resolution): MVP acceptance criteria."""

from pathlib import Path

import pytest

from kids_story_factory.audio.procedural import generate_default_assets
from kids_story_factory.models import StoryStatus as S
from kids_story_factory.pipeline.batch import BatchRunner
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator
from kids_story_factory.pipeline.retry import ProviderError
from kids_story_factory.providers.factory import ProviderOverrides
from kids_story_factory.providers.mock import (
    MockImageProvider,
    MockMusicProvider,
    MockTextProvider,
    MockTTSProvider,
    MockYouTubeProvider,
)
from kids_story_factory.spreadsheet.reader import create_template, read_sheet
from kids_story_factory.video.ffmpeg import probe, resolve_tools
from tests.conftest import FFMPEG, make_settings, story_input

pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")


class CountingImages(MockImageProvider):
    def __init__(self, fail_scene: int | None = None):
        super().__init__()
        self.fail_scene = fail_scene
        self.scene_calls: list[str] = []

    def edit(self, prompt, **kwargs):
        if self.fail_scene is not None and f"SCENE {self.fail_scene}:" in prompt:
            raise ProviderError("simulated bad request", provider="mock", status_code=400)
        self.scene_calls.append(prompt[prompt.find("SCENE"):].split("\n", 1)[0].strip())
        return super().edit(prompt, **kwargs)


def _ctx(project: Path, overrides: dict | None = None, mode: str = "DEV", **providers) -> ProductionContext:
    from kids_story_factory.config import deep_merge

    settings = make_settings(project, overrides=deep_merge({"pipeline": {"approval_mode": "AUTO"}}, overrides or {}),
                             mode=mode)
    tools = resolve_tools()
    providers.setdefault("tts", MockTTSProvider(tools, settings.story.wpm_for("pt-BR")))
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(**providers))
    ctx.extra["input_path"] = str(project / "input" / "stories.xlsx")
    return ctx


@pytest.fixture
def assets_project(project: Path) -> Path:
    generate_default_assets(resolve_tools(), project / "assets")
    return project


def test_mvp_story_to_ready_to_upload_and_idempotent_rerun(assets_project: Path):
    images = CountingImages()
    text = MockTextProvider()
    ctx = _ctx(assets_project, image=images, text=text)
    orchestrator = PipelineOrchestrator(ctx)
    manifest = orchestrator.run_story(story_input())

    assert manifest.status is S.READY_TO_UPLOAD, manifest.error_message
    paths = ctx.store.paths("T01")
    for artifact in (paths.manifest, paths.script, paths.prompts, paths.config_snapshot, paths.character_bible,
                     paths.visual_bible, paths.final_video, Path(manifest.thumbnail.path)):
        assert artifact.exists(), artifact
    info = probe(ctx.providers.ffmpeg, paths.final_video)
    assert info.video["codec_name"] == "h264" and info.audio["codec_name"] == "aac"
    assert (info.video["width"], info.video["height"]) == (320, 180)
    assert abs(info.duration - manifest.video.duration_seconds) < 0.2
    assert manifest.video.validation["fully_decodable"] and manifest.video.validation["faststart"]
    assert manifest.quality.passed and manifest.audio.music is not None
    assert all(p.audio and p.image for p in manifest.scenes)
    # narration is synchronised: each scene's audio starts inside its own scene window
    for production in manifest.scenes:
        timing = production.timeline
        assert timing["video_start"] <= timing["audio_start"]
        assert timing["audio_start"] + timing["audio_duration"] <= timing["video_start"] + timing["duration"]
    assert ctx.db.get_story("T01")["status"] == "READY_TO_UPLOAD"

    first_image_calls, first_text_calls = len(images.scene_calls), len(text.calls)
    again = orchestrator.run_story(story_input())
    assert again.status is S.READY_TO_UPLOAD
    assert len(images.scene_calls) == first_image_calls and len(text.calls) == first_text_calls


class FailingMusic(MockMusicProvider):
    def compose(self, prompt, **kwargs):
        raise ProviderError("missing_permissions", provider="elevenlabs", status_code=401)


def test_generated_music_is_paid_once_per_mood_and_used_in_the_mix(project: Path):
    music = MockMusicProvider(resolve_tools())
    ctx = _ctx(project, overrides={"music": {"generation": {"track_seconds": 20}}}, music=music)
    first = PipelineOrchestrator(ctx).run_story(story_input(story_id="M1", music_mood="happy"))
    second = PipelineOrchestrator(ctx).run_story(story_input(
        story_id="M2", music_mood="happy", title_seed="Davi e o Grande Prêmio", theme="esporte e concentração",
        protagonist="Davi, um menino que ama corridas", supporting_characters="Barto, um cachorro esperto",
        setting="o quintal de casa", moral="treinar com calma ajuda a aprender"))

    assert first.status is S.READY_TO_UPLOAD, first.error_message
    assert second.status is S.READY_TO_UPLOAD, second.error_message
    assert music.calls == 1  # the second story reuses the cached "happy" track
    for manifest in (first, second):
        assert manifest.audio.music["source"].startswith("mock:") and manifest.audio.music["mood"] == "happy"
        assert any(i.stage == "generate_music" for i in manifest.cost.items)
    bed = ctx.store.paths("M1").audio_dir / "music_bed.flac"
    # 20 s track looped to cover the whole story
    assert probe(ctx.providers.ffmpeg, bed).duration >= first.audio.mix_duration_seconds - 0.5
    assert "ukulele" in ctx.db._query("SELECT metadata FROM assets WHERE type = 'music' LIMIT 1")[0]["metadata"]


def test_music_generation_failure_falls_back_to_library(assets_project: Path):
    ctx = _ctx(assets_project, music=FailingMusic(resolve_tools()))
    manifest = PipelineOrchestrator(ctx).run_story(story_input(story_id="M3", music_mood="calm"))
    assert manifest.status is S.READY_TO_UPLOAD, manifest.error_message
    assert manifest.audio.music["id"] == "calm_pad"


def test_partial_image_failure_regenerates_only_failed_scene(project: Path):
    images = CountingImages(fail_scene=2)
    ctx = _ctx(project, image=images)
    orchestrator = PipelineOrchestrator(ctx)
    manifest = orchestrator.run_story(story_input(), until=S.IMAGES_GENERATED)
    assert manifest.status is S.RETRY_PENDING and manifest.status_before_error is S.AUDIO_GENERATED
    scene_count = len(manifest.scenes)
    assert len(images.scene_calls) == scene_count - 1

    images.fail_scene = None
    images.scene_calls.clear()
    tts_calls_before = ctx.providers.tts.inner.calls
    manifest = orchestrator.run_story(story_input(), until=S.IMAGES_GENERATED)
    assert manifest.status is S.IMAGES_GENERATED
    assert images.scene_calls == ["SCENE 2:"]
    assert ctx.providers.tts.inner.calls == tts_calls_before  # audio untouched
    assert manifest.retry_count == 1


def test_budget_exceeded_blocks(project: Path):
    ctx = _ctx(project, overrides={"budget": {"max_story_cost_usd": 0.0001}})

    class PaidText(MockTextProvider):
        name = "openai"

    ctx = _ctx(project, overrides={"budget": {"max_story_cost_usd": 0.0001}}, text=PaidText())
    manifest = PipelineOrchestrator(ctx).run_story(story_input())
    assert manifest.status is S.BLOCKED and manifest.error_code == "BUDGET_EXCEEDED"


def test_unsafe_script_is_blocked_before_any_media(project: Path):
    class UnsafeText(MockTextProvider):
        def _story(self, v):
            data = super()._story(v)
            data["scenes"][1]["narration"] += " Então o lobo pegou uma faca e havia sangue por toda parte."
            return data

    images = CountingImages()
    ctx = _ctx(project, text=UnsafeText(), image=images)
    manifest = PipelineOrchestrator(ctx).run_story(story_input())
    assert manifest.status is S.BLOCKED and manifest.error_code == "SAFETY_BLOCKED"
    assert images.calls == 0 and ctx.providers.tts.inner.calls == 0


def test_duration_out_of_range_rewrites_script(project: Path):
    tools = resolve_tools()
    slow_voice = MockTTSProvider(tools, words_per_minute=95)  # narration ~30% longer than planned
    text = MockTextProvider()
    ctx = _ctx(project, overrides={"story": {"max_duration_adjustments": 3}}, tts=slow_voice, text=text)
    manifest = PipelineOrchestrator(ctx).run_story(story_input(), until=S.AUDIO_GENERATED)
    assert "story_length_adjustment" in text.calls
    assert any(e.status == "DURATION_OUT_OF_RANGE" for e in manifest.history)
    assert manifest.status is S.AUDIO_GENERATED, manifest.error_message
    assert manifest.audio.duration_check["in_range"] is True
    assert manifest.script.duration_adjustments >= 1


def test_human_approval_then_staging_upload_to_published(assets_project: Path):
    channel = MockYouTubeProvider(assets_project / "channel.json", processing_polls=0)
    settings_overrides = {"pipeline": {"approval_mode": "HUMAN_APPROVAL", "enable_upload": True},
                          "youtube": {"processing_poll_seconds": 1}}
    ctx = _ctx(assets_project, overrides=settings_overrides, mode="STAGING", youtube=channel)
    orchestrator = PipelineOrchestrator(ctx)
    manifest = orchestrator.run_story(story_input())
    assert manifest.status is S.QUALITY_CHECKED and not manifest.approval.approved

    orchestrator.approve("T01", by="tester")
    manifest = orchestrator.run_story(story_input())
    assert manifest.status is S.PUBLISHED, manifest.error_message
    assert manifest.youtube.video_id and manifest.youtube.privacy_status == "private"
    assert manifest.youtube.thumbnail_set
    body = channel._load()["videos"][manifest.youtube.video_id]["body"]
    assert body["status"]["selfDeclaredMadeForKids"] is True and body["status"]["privacyStatus"] == "private"

    again = orchestrator.run_story(story_input())
    assert again.status is S.PUBLISHED and len(channel._load()["videos"]) == 1

    public = orchestrator.set_youtube_privacy("T01", "public", by="tester")
    assert public.youtube.privacy_status == "public"
    assert channel._load()["videos"][public.youtube.video_id]["privacy"] == "public"
    assert ctx.db.get_upload("T01")["privacy_status"] == "public"


def test_link_manual_upload_marks_published_and_prevents_reupload(project: Path):
    channel = MockYouTubeProvider(project / "channel.json", processing_polls=0)
    manual = channel.upload_video(project / "config" / "settings.yaml", {"snippet": {"description": "manual"},
                                                                          "status": {"privacyStatus": "public"}},
                                  chunk_size_bytes=1)
    ctx = _ctx(project, overrides={"pipeline": {"approval_mode": "HUMAN_APPROVAL", "enable_upload": True}},
               mode="STAGING", youtube=channel)
    orchestrator = PipelineOrchestrator(ctx)
    assert orchestrator.run_story(story_input()).status is S.QUALITY_CHECKED
    channel.get_processing_status(manual.video_id)  # first poll -> succeeded on the next call
    manifest = orchestrator.link_existing_upload("T01", manual.video_id, by="tester")
    assert manifest.status is S.PUBLISHED and manifest.youtube.video_id == manual.video_id
    assert ctx.db.get_story("T01")["youtube_video_id"] == manual.video_id
    again = orchestrator.run_story(story_input())
    assert again.status is S.PUBLISHED and len(channel._load()["videos"]) == 1


def test_dev_mode_never_uploads(project: Path):
    channel = MockYouTubeProvider(project / "channel.json")
    ctx = _ctx(project, overrides={"pipeline": {"enable_upload": True}}, youtube=channel)
    assert ctx.settings.pipeline.enable_upload is False  # DEV forces it off
    manifest = PipelineOrchestrator(ctx).run_story(story_input())
    assert manifest.status is S.READY_TO_UPLOAD and not channel.state_file.exists()


def test_batch_processes_sheet_and_writes_back(project: Path):
    from kids_story_factory.spreadsheet.validator import validate_sheet

    sheet = create_template(project / "input" / "stories.xlsx", include_examples=False)
    from openpyxl import load_workbook

    wb = load_workbook(sheet)
    ws = wb["Stories"]
    headers = [c.value for c in ws[1]]
    for sid, title in (("B1", "O Ursinho e a Lua"), ("B2", "A Tartaruga Viajante")):
        row = story_input(story_id=sid, title_seed=title).model_dump()
        ws.append([row.get(h) for h in headers])
    wb.save(sheet)

    ctx = _ctx(project, overrides={"pipeline": {"max_parallel_stories": 2}})
    stories = validate_sheet(read_sheet(sheet), ctx.settings).valid_stories
    ctx.batch_id = "batch-test"
    report = BatchRunner(ctx).run(stories, until=S.SCRIPT_APPROVED)
    assert report.results == {"B1": "SCRIPT_APPROVED", "B2": "SCRIPT_APPROVED"}
    statuses = {r.story_id: r.values.get("status") for r in read_sheet(sheet).rows}
    assert statuses == {"B1": "SCRIPT_APPROVED", "B2": "SCRIPT_APPROVED"}
