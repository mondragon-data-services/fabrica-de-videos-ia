"""A documentary through the whole pipeline (mock providers, real FFmpeg): every layer uses the documentary
profile, and it reaches YouTube as a normal video — never made for kids, never labelled a bedtime story."""

from pathlib import Path

import pytest

from kids_story_factory.audio.procedural import generate_default_assets
from kids_story_factory.models import ContentType
from kids_story_factory.models import StoryStatus as S
from kids_story_factory.pipeline.batch import BatchRunner
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator
from kids_story_factory.profiles import profile_for
from kids_story_factory.providers.factory import ProviderOverrides
from kids_story_factory.providers.mock import (
    MockImageProvider,
    MockMusicProvider,
    MockTextProvider,
    MockTTSProvider,
    MockYouTubeProvider,
)
from kids_story_factory.spreadsheet.reader import DOCUMENTARY_SHEET_NAME, create_template, read_sheet
from kids_story_factory.spreadsheet.workbook import load_validation
from kids_story_factory.video.ffmpeg import resolve_tools
from tests.conftest import FFMPEG, documentary_input, make_settings, story_input

pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")

KIDS_SUFFIX = "História Infantil para Dormir"


class RecordingImages(MockImageProvider):
    """Records every prompt once: the mock edit() delegates to generate(), so generate() alone sees both paths."""

    def __init__(self) -> None:
        super().__init__()
        self.prompts: list[str] = []

    def generate(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return super().generate(prompt, **kwargs)


class RecordingTTS(MockTTSProvider):
    def __init__(self, tools, words_per_minute):
        super().__init__(tools, words_per_minute)
        self.voices: list[str] = []

    def synthesize(self, text, *, voice_id, **kwargs):
        self.voices.append(voice_id)
        return super().synthesize(text, voice_id=voice_id, **kwargs)


class RecordingMusic(MockMusicProvider):
    def __init__(self, tools):
        super().__init__(tools)
        self.prompts: list[str] = []

    def compose(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return super().compose(prompt, **kwargs)


# Short scenes so a 1.5-minute test documentary still has several beats
FAST_DOC = {"documentary": {"seconds_per_scene": 20}, "music": {"generation": {"track_seconds": 20}}}


def _ctx(project: Path, overrides: dict | None = None, mode: str = "DEV", **providers) -> ProductionContext:
    from kids_story_factory.config import deep_merge

    settings = make_settings(project, overrides=deep_merge(deep_merge({"pipeline": {"approval_mode": "AUTO"}}, FAST_DOC),
                                                           overrides or {}), mode=mode)
    # The mock narrator reads at the documentary pace, as the real narrator is planned to
    providers.setdefault("tts", MockTTSProvider(resolve_tools(),
                                                profile_for(settings, ContentType.DOCUMENTARY).wpm_for("pt-BR")))
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(**providers))
    ctx.extra["input_path"] = str(project / "input" / "stories.xlsx")
    return ctx


@pytest.fixture
def assets_project(project: Path) -> Path:
    generate_default_assets(resolve_tools(), project / "assets")
    return project


def test_documentary_is_produced_end_to_end_and_published_as_a_normal_video(assets_project: Path):
    tools = resolve_tools()
    channel = MockYouTubeProvider(assets_project / "channel.json", processing_polls=0)
    text, images, music = MockTextProvider(), RecordingImages(), RecordingMusic(tools)
    settings_probe = make_settings(assets_project, FAST_DOC)
    tts = RecordingTTS(tools, profile_for(settings_probe, ContentType.DOCUMENTARY).wpm_for("pt-BR"))
    ctx = _ctx(assets_project, overrides={"pipeline": {"approval_mode": "HUMAN_APPROVAL", "enable_upload": True},
                                          "youtube": {"processing_poll_seconds": 1}},
               mode="STAGING", youtube=channel, text=text, image=images, tts=tts, music=music)
    orchestrator = PipelineOrchestrator(ctx)
    doc = documentary_input()

    manifest = orchestrator.run_story(doc)
    assert manifest.status is S.QUALITY_CHECKED, manifest.error_message
    assert manifest.content_type is ContentType.DOCUMENTARY
    assert manifest.quality.passed

    # Script: documentary prompt and documentary arc
    assert "documentary_story_generation" in text.calls
    assert "story_generation" not in text.calls
    assert {"documentary_character_bible", "documentary_safety_review", "documentary_thumbnail_text_check"} <= set(
        text.calls)
    beats = [s.beat for s in manifest.story_script.scenes]
    assert beats[0] == "hook"
    assert beats[-1] == "closing"

    # Voice: the row's narrator; music: the documentary underscore, never the children's template
    assert set(tts.voices) == {"voice-doc"}
    assert music.prompts
    for prompt in music.prompts:
        assert "science documentary" in prompt
        assert "children" not in prompt

    # Images: documentary look, documentary prompts
    assert manifest.visual_bible.style_key == "documentary_natural_history"
    scene_prompts = [p for p in images.prompts if "DOCUMENTARY SHOT" in p]
    assert len(scene_prompts) == len(manifest.story_script.scenes)
    assert any("SUBJECT REFERENCE PLATE" in p for p in images.prompts)
    everything = "\n".join(images.prompts)
    for kids_only in ("Gentle, readable faces", "children's story", "bedtime", "no extra people or creatures"):
        assert kids_only not in everything, kids_only

    # The closing scene keeps the calm zoom-out ending
    assert manifest.scenes[-1].timeline["motion"]["type"] == "slow_zoom_out"

    orchestrator.approve(doc.story_id, by="tester")
    manifest = orchestrator.run_story(doc)
    assert manifest.status is S.PUBLISHED, manifest.error_message
    body = channel._load()["videos"][manifest.youtube.video_id]["body"]
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert body["snippet"]["categoryId"] == "27"
    assert KIDS_SUFFIX not in body["snippet"]["title"]
    assert not body["snippet"]["title"].endswith(" | ")
    kids_tags = {t.lower() for t in ctx.settings.youtube.default_tags}
    assert not kids_tags & {t.lower() for t in body["snippet"]["tags"]}
    assert "A grande ideia" in body["snippet"]["description"]
    assert "crianças de" not in body["snippet"]["description"]


def test_a_kids_story_in_the_same_context_is_still_a_bedtime_story(assets_project: Path):
    channel = MockYouTubeProvider(assets_project / "channel.json", processing_polls=0)
    ctx = _ctx(assets_project, overrides={"pipeline": {"approval_mode": "AUTO", "enable_upload": True},
                                          "youtube": {"processing_poll_seconds": 1}},
               mode="STAGING", youtube=channel,
               tts=MockTTSProvider(resolve_tools(), make_settings(assets_project).story.wpm_for("pt-BR")))
    manifest = PipelineOrchestrator(ctx).run_story(story_input())
    assert manifest.status is S.PUBLISHED, manifest.error_message
    assert manifest.content_type is ContentType.KIDS
    body = channel._load()["videos"][manifest.youtube.video_id]["body"]
    assert body["status"]["selfDeclaredMadeForKids"] is True
    assert body["snippet"]["title"].endswith(KIDS_SUFFIX)


def test_one_batch_produces_both_tabs_and_writes_each_back_to_its_own_tab(project: Path, monkeypatch):
    from openpyxl import load_workbook

    sheet = create_template(project / "input" / "stories.xlsx", include_examples=False)
    workbook = load_workbook(sheet)
    for tab, story in (("Stories", story_input(story_id="K1")), (DOCUMENTARY_SHEET_NAME, documentary_input())):
        headers = [c.value for c in workbook[tab][1]]
        row = story.model_dump(mode="json")
        workbook[tab].append([row.get(h) for h in headers])
    workbook.save(sheet)
    monkeypatch.setenv("KSF_INPUT", str(sheet))

    ctx = _ctx(project)
    stories = load_validation(ctx.settings).valid_stories
    assert {s.story_id: s.content_type for s in stories} == {"K1": ContentType.KIDS,
                                                             "DOC01": ContentType.DOCUMENTARY}
    ctx.batch_id = "batch-both"
    report = BatchRunner(ctx).run(stories, until=S.SCRIPT_APPROVED)
    assert report.results == {"K1": "SCRIPT_APPROVED", "DOC01": "SCRIPT_APPROVED"}
    kids = {r.story_id: r.values.get("status") for r in read_sheet(sheet, "Stories").rows}
    docs = {r.story_id: r.values.get("status") for r in read_sheet(sheet, DOCUMENTARY_SHEET_NAME).rows}
    assert kids == {"K1": "SCRIPT_APPROVED"}
    assert docs == {"DOC01": "SCRIPT_APPROVED"}
