from datetime import UTC, datetime, timedelta

from kids_story_factory.config import Mode
from kids_story_factory.models import Manifest, ScriptCharacter, Scene, StoryScript
from kids_story_factory.story.prompts import PromptLibrary
from kids_story_factory.youtube.metadata import build_metadata, limit_tags, validate_metadata
from tests.conftest import make_settings, story_input


def _manifest() -> Manifest:
    script = StoryScript(
        title="Lilo e a Estrela Perdida", logline="Lilo ajuda uma estrelinha a voltar para o céu.",
        moral="Ajudar os amigos nos faz corajosos", opening="Era uma vez.",
        characters=[ScriptCharacter(name="Lilo", role="protagonist", species="rabbit", short_description="x")],
        scenes=[Scene(scene_number=1, beat="introduction", purpose="p", narration="Era uma vez uma coelhinha.",
                      emotion="calm", visual_description="a rabbit in a forest", characters=["Lilo"],
                      environment="forest", composition="wide", estimated_duration_seconds=5)],
        ending="Fim.")
    m = Manifest(story_id="001", pipeline_version="1", prompt_version="1", input_hash="abcdef1234567890")
    m.script.data = script
    return m


def test_generated_metadata_is_natural_and_valid(project):
    settings = make_settings(project, mode="PRODUCTION")
    prompts = PromptLibrary.load(project / "config" / "prompts.yaml")
    meta = build_metadata(_manifest(), story_input(story_id="001"), settings, prompts)
    assert meta.title == "Lilo e a Estrela Perdida | História Infantil para Dormir"
    assert "4 a 6 anos" in meta.description and "Ajudar os amigos" in meta.description
    assert meta.marker == "ksf:001:abcdef123456" and meta.description.endswith(meta.marker)
    assert "história para dormir" in meta.tags
    assert meta.made_for_kids is True and meta.privacy_status == "private"
    assert "na sua empresa" not in meta.description  # the service line never goes on made-for-kids videos
    assert validate_metadata(meta) == []
    body = meta.to_api_body()
    assert body["status"]["selfDeclaredMadeForKids"] is True
    assert body["status"]["containsSyntheticMedia"] is True
    assert body["snippet"]["defaultAudioLanguage"] == "pt-BR"


def test_overrides_win_and_privacy_is_forced_private_when_not_production(project):
    prompts = PromptLibrary.load(project / "config" / "prompts.yaml")
    story = story_input(story_id="001", youtube_title="Meu título", youtube_description="Descrição manual",
                        youtube_tags="a, b, a", youtube_privacy="public")
    staging = make_settings(project, mode="STAGING")
    meta = build_metadata(_manifest(), story, staging, prompts)
    assert meta.title == "Meu título" and meta.description.startswith("Descrição manual")
    assert meta.tags == ["a", "b"]
    assert meta.privacy_status == "private" and any("STAGING" in n for n in meta.notes)

    production = make_settings(project, mode="PRODUCTION", overrides={"youtube": {"api_project_verified": True}})
    assert build_metadata(_manifest(), story, production, prompts).privacy_status == "public"
    assert production.mode is Mode.PRODUCTION


def test_unverified_project_uploads_private(project):
    prompts = PromptLibrary.load(project / "config" / "prompts.yaml")
    settings = make_settings(project, mode="PRODUCTION")
    meta = build_metadata(_manifest(), story_input(youtube_privacy="public"), settings, prompts)
    assert meta.privacy_status == "private"


def test_scheduled_publication_requires_private(project):
    prompts = PromptLibrary.load(project / "config" / "prompts.yaml")
    settings = make_settings(project, mode="PRODUCTION", overrides={"youtube": {"api_project_verified": True}})
    future = datetime.now(UTC) + timedelta(days=2)
    meta = build_metadata(_manifest(), story_input(youtube_privacy="public", scheduled_at=future), settings, prompts)
    assert meta.privacy_status == "private" and meta.publish_at and meta.publish_at.endswith("Z")
    assert validate_metadata(meta) == []


def test_validation_catches_problems(project):
    prompts = PromptLibrary.load(project / "config" / "prompts.yaml")
    meta = build_metadata(_manifest(), story_input(), make_settings(project), prompts)
    meta.title = "x" * 120
    meta.description = "<b>" + "y" * 6000
    meta.made_for_kids = False
    errors = validate_metadata(meta)
    assert any("title longer" in e for e in errors)
    assert any("5000 bytes" in e for e in errors)
    assert any("made for kids" in e for e in errors)
    assert any("marker" in e for e in errors)


def test_tag_limit():
    tags = limit_tags([f"tag number {i}" for i in range(100)])
    assert sum(len(t) + 3 for t in tags) <= 500 + 3
