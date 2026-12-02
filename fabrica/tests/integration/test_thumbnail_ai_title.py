"""AI-lettered thumbnail: vision proofreading, retry with feedback, overlay fallback."""

from pathlib import Path

import pytest

from kids_story_factory.models import StoryStatus as S
from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator
from kids_story_factory.providers.mock import MockImageProvider, MockTextProvider
from kids_story_factory.thumbnail.generator import thumbnail_title
from tests.conftest import FFMPEG, story_input
from tests.integration.test_pipeline_e2e import _ctx

pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")


class ProofreadingText(MockTextProvider):
    """Rejects the first `rejections` thumbnail proofreads with a misspelling (or a character mismatch)."""

    def __init__(self, rejections: int, wrong_character: bool = False):
        super().__init__()
        self.rejections = rejections
        self.wrong_character = wrong_character
        self.image_payloads: list[int] = []
        self.check_prompts: list[str] = []

    def generate_json(self, **kwargs):
        if kwargs["schema_name"] == "thumbnail_text_check":
            self.image_payloads.append(len(kwargs.get("images") or []))
            self.check_prompts.append(kwargs["user"])
            if self.rejections > 0:
                self.rejections -= 1
                from kids_story_factory.models import TextResult

                if self.wrong_character:
                    return TextResult(model="mock", provider="mock", data={
                        "text_found": str(kwargs["variables"]["title"]), "matches_title": True, "spelling_issues": [],
                        "extra_text": False, "readable_small": True, "misleading": False, "characters_match": False,
                        "character_issues": ["Tuco is drawn as a brown moth instead of a glowing firefly"],
                        "score": 0.5})
                return TextResult(model="mock", provider="mock", data={
                    "text_found": "O Ursinho que Qeria Tocar a Lúa", "matches_title": False,
                    "spelling_issues": ["Qeria", "Lúa"], "extra_text": False, "readable_small": True,
                    "misleading": False, "characters_match": True, "character_issues": [], "score": 0.4})
        return super().generate_json(**kwargs)


class RecordingImages(MockImageProvider):
    def __init__(self):
        super().__init__()
        self.titled_prompts: list[str] = []

    def edit(self, prompt, **kwargs):
        if "YOUTUBE THUMBNAIL" in prompt:
            self.titled_prompts.append(prompt)
        return super().edit(prompt, **kwargs)


def _run(project: Path, text, images, overrides=None):
    ctx = _ctx(project, overrides={"thumbnail": {"title_mode": "ai", **(overrides or {})}}, text=text, image=images)
    manifest = PipelineOrchestrator(ctx).run_story(story_input(), until=S.THUMBNAIL_GENERATED)
    assert manifest.status is S.THUMBNAIL_GENERATED, manifest.error_message
    return ctx, manifest


def test_ai_title_accepted_after_retry_with_feedback(project: Path):
    text, images = ProofreadingText(rejections=1), RecordingImages()
    _, manifest = _run(project, text, images)
    report = manifest.thumbnail.validation["title_check"]
    assert manifest.thumbnail.source == "ai_titled" and report["verified"] is True
    assert [a["accepted"] for a in report["attempts"]] == [False, True]
    assert len(images.titled_prompts) == 2
    assert "Qeria" in images.titled_prompts[1] and "EXACTLY" in images.titled_prompts[1]
    assert f'"{manifest.story_script.title}"' in images.titled_prompts[0]
    # the rendered thumbnail plus every cast member's model sheet are attached to the vision check
    sheets = len(manifest.character_references)
    assert text.image_payloads == [1 + sheets, 1 + sheets]
    assert "image 2 is the model sheet of" in text.check_prompts[0]


def test_character_mismatch_is_rejected_with_feedback(project: Path):
    text, images = ProofreadingText(rejections=1, wrong_character=True), RecordingImages()
    _, manifest = _run(project, text, images)
    report = manifest.thumbnail.validation["title_check"]
    assert [a["accepted"] for a in report["attempts"]] == [False, True]
    assert "brown moth" in images.titled_prompts[1] and "model sheets exactly" in images.titled_prompts[1]


def test_persistent_character_mismatch_falls_back_to_a_faithful_scene_image(project: Path):
    text, images = ProofreadingText(rejections=99, wrong_character=True), RecordingImages()
    _, manifest = _run(project, text, images, {"title_max_attempts": 2})
    report = manifest.thumbnail.validation["title_check"]
    assert manifest.thumbnail.source == "scene_image" and report["character_mismatch"] is True


def test_overlay_fallback_when_title_never_matches(project: Path):
    text, images = ProofreadingText(rejections=99), RecordingImages()
    _, manifest = _run(project, text, images, {"title_max_attempts": 2})
    report = manifest.thumbnail.validation["title_check"]
    assert manifest.thumbnail.source == "ai" and report["fallback"] == "overlay"
    assert len(report["attempts"]) == 2 and Path(manifest.thumbnail.path).exists()
    assert not str(report["title"]).endswith("…")  # a title that fits is never cut with "…" (a real case: "…da…")


def test_regenerate_thumbnail_keeps_status(project: Path):
    text, images = ProofreadingText(rejections=0), RecordingImages()
    ctx, manifest = _run(project, text, images)
    before = manifest.status
    again = PipelineOrchestrator(ctx).regenerate_thumbnail("T01", force=True)
    assert again.status is before and again.thumbnail.source == "ai_titled"


def test_thumbnail_title_keeps_full_title_unless_too_long():
    assert thumbnail_title("O Ursinho que Queria Tocar a Lua", 5) == "O Ursinho que Queria Tocar a Lua"
    long_title = "A Grande Aventura da Pequena Tartaruga que Queria Conhecer Todos os Mares"
    assert thumbnail_title(long_title, 5).endswith("…")
    # 8 words but only 39 characters: it fits on a thumbnail, so it must not be cut at max_title_words (7)
    assert thumbnail_title("Bia, o Téo e o Tubarãozinho da Lagoa", 7) == "Bia, o Téo e o Tubarãozinho da Lagoa"
