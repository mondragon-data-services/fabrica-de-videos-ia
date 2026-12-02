"""Narration transcript QA with a fake speech-to-text provider."""

from pathlib import Path

from kids_story_factory.models import Manifest, SceneAudioInfo, ScriptCharacter, Scene, StoryScript
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import ProviderError
from kids_story_factory.providers.base import TranscriptionProvider
from kids_story_factory.providers.factory import ProviderOverrides
from kids_story_factory.quality.transcript import check_narration_transcripts, text_similarity
from tests.conftest import make_settings, story_input


class FakeSTT(TranscriptionProvider):
    name = "fake"

    def __init__(self, heard: dict[str, str] | None = None, error: ProviderError | None = None):
        self.heard, self.error, self.calls = heard or {}, error, 0

    def transcribe(self, audio_path: Path, *, model_id: str, language: str | None = None):
        self.calls += 1
        if self.error:
            raise self.error
        return {"text": self.heard[audio_path.name], "request_id": "stt-1"}


def _manifest(project: Path) -> Manifest:
    narrations = ["Era uma vez uma coelhinha chamada Lilo que adorava olhar as estrelas.",
                  "Tuco, o vaga-lume, acendeu sua luz e mostrou o caminho de casa."]
    script = StoryScript(title="T", logline="Lilo e Tuco encontram o caminho.", moral="m", opening="o", ending="e",
                         characters=[ScriptCharacter(name="Lilo", role="protagonist", species="rabbit", short_description="x")],
                         scenes=[Scene(scene_number=i + 1, beat="introduction", purpose="p", narration=n, emotion="calm",
                                       visual_description="rabbit in forest", characters=["Lilo"], environment="forest",
                                       composition="wide", estimated_duration_seconds=5) for i, n in enumerate(narrations)])
    manifest = Manifest(story_id="T01", pipeline_version="1", prompt_version="1")
    manifest.script.data = script
    for i in range(2):
        path = project / f"scene_{i + 1}.mp3"
        path.write_bytes(b"audio" + bytes([i]))
        manifest.scene(i + 1).audio = SceneAudioInfo(path=str(path), hash=f"h{i}", file_hash=f"f{i}", characters=10,
                                                     duration_seconds=5, provider="x", model="m", voice_id="v",
                                                     output_format="mp3_44100_128")
    return manifest


def test_similarity_ignores_case_and_punctuation():
    assert text_similarity("Era uma vez, Lilo!", "era uma vez lilo") == 1.0
    assert text_similarity("Era uma vez Lilo", "Era uma vez") < 1.0


def test_transcript_check_flags_skipped_sentence_and_caches(project: Path):
    stt = FakeSTT({"scene_1.mp3": "Era uma vez uma coelhinha chamada Lilo que adorava olhar as estrelas.",
                   "scene_2.mp3": "Tuco acendeu."})
    settings = make_settings(project, overrides={"audio": {"transcript_check_enabled": True}})
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(transcription=stt))
    manifest = _manifest(project)
    check = check_narration_transcripts(ctx, manifest, story_input())
    assert check.status == "WARN" and not check.critical
    assert "scene 2" in check.details["warnings"][0]
    assert check_narration_transcripts(ctx, manifest, story_input()).status == "WARN"
    assert stt.calls == 2  # second run served from cache

    critical = make_settings(project, overrides={"audio": {"transcript_check_enabled": True,
                                                           "transcript_check_critical": True}})
    ctx2 = ProductionContext.build(critical, overrides=ProviderOverrides(transcription=stt))
    assert check_narration_transcripts(ctx2, manifest, story_input()).status == "FAIL"


def test_missing_permission_is_a_warning_not_a_block(project: Path):
    stt = FakeSTT(error=ProviderError("missing the permission speech_to_text", status_code=401))
    settings = make_settings(project, overrides={"audio": {"transcript_check_enabled": True,
                                                           "transcript_check_critical": True}})
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(transcription=stt))
    check = check_narration_transcripts(ctx, _manifest(project), story_input())
    assert check.status == "WARN" and not check.critical
    assert "speech_to_text" in check.details["warnings"][0]


def test_disabled_by_default(project: Path):
    ctx = ProductionContext.build(make_settings(project))
    assert check_narration_transcripts(ctx, _manifest(project), story_input()).status == "SKIP"
