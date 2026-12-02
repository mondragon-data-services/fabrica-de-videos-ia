"""Generation and publishing per content profile: documentaries get their own prompts, voice, music, look and
YouTube settings, and kids stories produce exactly the prompts and cache keys they did before."""

import pytest

from kids_story_factory.models import (
    CharacterBible,
    CharacterProfile,
    ContentType,
    Manifest,
    Scene,
    ScriptCharacter,
    StoryScript,
)
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import DOCUMENTARY_PROMPT_PREFIX, profile_for
from kids_story_factory.story.planner import plan_story
from kids_story_factory.story.prompts import PromptLibrary
from kids_story_factory.visual.prompt_builder import ImagePromptBuilder
from kids_story_factory.visual.visual_bible import StyleLibrary
from kids_story_factory.youtube.metadata import YouTubeMetadata, build_metadata, validate_metadata
from tests.conftest import SERVICE_ON, documentary_input, make_settings, story_input


def _library(settings) -> PromptLibrary:
    return PromptLibrary.load(settings.config_dir / "prompts.yaml")


def _styles(settings) -> StyleLibrary:
    return StyleLibrary.load(settings.config_dir / "styles.yaml")


def _script(beats: list[str], cast: list[str] | None = None) -> StoryScript:
    return StoryScript(
        title="Do Lobo ao Border Collie", logline="Como o lobo virou o melhor amigo do homem.",
        moral="todo cachorro carrega um lobo dentro de si", opening="Esse olhar tem milhões de anos.",
        characters=[ScriptCharacter(name="Nina", role="protagonist", species="Border Collie", short_description="x")],
        scenes=[Scene(scene_number=i + 1, beat=b, purpose="p", narration="Esse olhar tem milhões de anos.",
                      emotion="awe", visual_description=f"shot {i + 1}: a wolf pack crossing the tundra",
                      characters=cast if cast is not None else ["Nina"], environment="Ice Age steppe",
                      composition="wide", estimated_duration_seconds=5) for i, b in enumerate(beats)],
        ending="E ela nunca vai atacar.")


def _bible() -> CharacterBible:
    return CharacterBible(characters=[CharacterProfile(
        name="Nina", role="protagonist", species="Border Collie", age_appearance="adult dog", fur="black and white",
        eyes="brown", clothing="none", body="medium herding dog", personality="alert",
        visual_signature=["white blaze on the muzzle"])])


def _manifest(content_type: ContentType, beats: list[str]) -> Manifest:
    manifest = Manifest(story_id="DOC01" if content_type is ContentType.DOCUMENTARY else "001",
                        content_type=content_type, pipeline_version="1", prompt_version="1",
                        input_hash="abcdef1234567890")
    manifest.script.data = _script(beats)
    return manifest


# ---------------------------------------------------------------------------------------------- images


def test_kids_image_prompts_are_byte_identical_with_the_kids_profile(settings):
    # Before documentaries the builder had no profile. The kids profile must change nothing: same prompt
    # text means same image cache keys, so no kids image is ever paid for twice.
    rules = _styles(settings).continuity_rules
    legacy = ImagePromptBuilder(_library(settings), rules)
    profiled = ImagePromptBuilder(_library(settings), rules, profile_for(settings, ContentType.KIDS))
    visual = _styles(settings).build("").bible
    script = _script(["introduction", "discovery", "calm_closing"])
    for scene in [*script.scenes, script.scenes[0].model_copy(update={"characters": []})]:
        assert legacy.scene_prompt(scene, visual, _bible()).text == profiled.scene_prompt(scene, visual, _bible()).text
    assert legacy.reference_prompt(_bible().characters[0], visual).text == \
        profiled.reference_prompt(_bible().characters[0], visual).text
    assert legacy.thumbnail_prompt(script, visual, _bible()).text == profiled.thumbnail_prompt(script, visual,
                                                                                            _bible()).text


def test_documentary_scene_without_recurring_characters_may_show_animals(settings):
    builder = ImagePromptBuilder(_library(settings), _styles(settings).continuity_rules,
                                 profile_for(settings, ContentType.DOCUMENTARY))
    scene = _script(["hook"], cast=[]).scenes[0]
    text = builder.scene_prompt(scene, _styles(settings).build("", "documentary_natural_history").bible, _bible()).text
    assert "DOCUMENTARY SHOT 1" in text
    assert "a wolf pack crossing the tundra" in text
    assert "NOBODY is in this scene" not in text  # the kids rule would draw an empty tundra
    assert "no extra people or creatures" not in text
    assert "Gentle, readable faces" not in text


def test_documentary_thumbnail_is_built_around_the_hook(settings):
    builder = ImagePromptBuilder(_library(settings), "rules", profile_for(settings, ContentType.DOCUMENTARY))
    script = _script(["hook", "discovery", "closing"])
    assert builder.thumbnail_key_scene(script, builder.key_beat).beat == "hook"
    assert ImagePromptBuilder.thumbnail_key_scene(script).beat == "discovery"  # kids default unchanged


def test_documentary_default_style_is_never_the_kids_storybook(settings):
    styles = _styles(settings)
    doc_default = profile_for(settings, ContentType.DOCUMENTARY).default_style
    assert styles.build("", doc_default).bible.style_key == "documentary_natural_history"
    assert styles.build("", "").bible.style_key == styles.default_style  # kids unchanged
    free = styles.build("golden hour, misty", doc_default).bible
    assert free.style_key == "documentary_natural_history"
    assert "misty" in free.extra_notes
    assert "bedtime" not in free.to_prompt_text().lower()


# ---------------------------------------------------------------------------------------------- script prompt


def test_kids_script_variables_are_exactly_the_legacy_ones(settings):
    from kids_story_factory.story.generator import StoryGenerator

    ctx = ProductionContext.build(settings)
    story = story_input(hook="ignored", key_facts="ignored")
    variables = StoryGenerator(ctx).variables(story, plan_story(story, settings))
    assert set(variables) == {"language", "title_seed", "theme", "age_min", "age_max", "protagonist",
                              "supporting_characters", "setting", "moral", "music_mood", "target_seconds",
                              "target_words", "min_words", "max_words", "scene_count", "words_per_scene",
                              "words_per_second", "beats", "sfx_ids"}


def test_documentary_script_prompt_carries_the_producer_facts(settings):
    from kids_story_factory.story.generator import StoryGenerator

    ctx = ProductionContext.build(settings)
    story = documentary_input(duration_minutes=10)  # a real length: every beat gets scenes
    variables = StoryGenerator(ctx).variables(story, plan_story(story, settings))
    _, user = _library(settings).render("documentary_story_generation", variables)
    assert story.key_facts in user
    assert story.hook in user
    assert "EVITAR" in user
    assert "investigation:" in user
    assert "calm_closing" not in user
    empty = documentary_input(key_facts="", hook="")
    variables = StoryGenerator(ctx).variables(empty, plan_story(empty, settings))
    assert "well-established scientific consensus" in variables["key_facts"]


class ScriptedLength:
    """Mock text provider whose script-generation answers are scaled (None = an invalid answer)."""

    def __new__(cls, factors):
        from kids_story_factory.providers.mock import MockTextProvider

        class _Provider(MockTextProvider):
            def generate_json(self, *, system, user, schema, schema_name, variables=None, images=None):
                if schema_name.endswith("story_generation"):
                    self.requests.append(user)
                    factor = self.factors.pop(0) if self.factors else 1.0
                    if factor is None:
                        return super().generate_json(system=system, user=user, schema=schema,
                                                     schema_name="safety_review", variables={})
                    variables = {**(variables or {}),
                                 "words_per_scene": int(int((variables or {})["words_per_scene"]) * factor)}
                return super().generate_json(system=system, user=user, schema=schema, schema_name=schema_name,
                                             variables=variables, images=images)

        provider = _Provider()
        provider.factors, provider.requests = list(factors), []
        return provider


def _generate(settings, story, factors):
    from kids_story_factory.providers.factory import ProviderOverrides
    from kids_story_factory.story.generator import StoryGenerator

    text = ScriptedLength(factors)
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(text=text))
    generated = StoryGenerator(ctx).generate(story, ctx.store.create(story, "1"))
    return generated, text


@pytest.mark.parametrize(("factors", "attempt"), [
    ([0.65, 1.0], 2),          # short, then right: the right one
    ([0.65, 0.65, 0.65], 3),   # always short: the last one, production goes on
    ([0.65, None, None], 1),   # short, then invalid answers: the valid short one
])
def test_short_documentary_script_is_asked_again_before_narration(settings, factors, attempt):
    story = documentary_input(duration_minutes=2)
    generated, text = _generate(settings, story, factors)
    assert generated.attempts == attempt
    assert "must have at least" in text.requests[1]  # the retry says what was wrong


def test_short_kids_script_keeps_the_established_behaviour(settings):
    generated, text = _generate(settings, story_input(duration_minutes=2), [0.65, 1.0])
    assert generated.attempts == 1
    assert len(text.requests) == 1


# ---------------------------------------------------------------------------------------------- voice and music


def test_documentary_narrator_comes_before_the_kids_defaults(project, monkeypatch):
    from kids_story_factory.audio.tts import VoiceGenerator

    monkeypatch.setenv("ELEVENLABS_DEFAULT_VOICE_ID", "kids-env-voice")
    settings = make_settings(project, {"documentary": {"voice_id": "doc-narrator"}})
    voices = VoiceGenerator(ProductionContext.build(settings))
    assert voices.voice_config(documentary_input(voice_id="")).voice_id == "doc-narrator"
    assert voices.voice_config(documentary_input(voice_id="row-voice")).voice_id == "row-voice"
    assert voices.voice_config(story_input(voice_id="")).voice_id == "kids-env-voice"  # kids chain unchanged


def test_music_prompt_per_profile(settings):
    from kids_story_factory.audio.music import MusicComposer

    composer = MusicComposer(ProductionContext.build(settings))
    kids = story_input(music_mood="calm")
    cfg = settings.music.generation
    legacy = cfg.prompt_template.format(mood=cfg.describe_mood(kids.music_mood), context="", age_min=kids.age_min,
                                        age_max=kids.age_max)
    assert composer.prompt(kids) == legacy  # same prompt, same cached track
    doc = composer.prompt(documentary_input(music_mood="documentary"))
    assert "science documentary" in doc
    assert "children" not in doc
    assert "wonder" in doc


# ---------------------------------------------------------------------------------------------- safety


def test_moderation_rules_per_profile(settings):
    kids = profile_for(settings, ContentType.KIDS)
    doc = profile_for(settings, ContentType.DOCUMENTARY)
    assert kids.moderation_blocks({"violence"})
    assert not doc.moderation_blocks({"violence"})  # a wolf taking its prey
    assert doc.moderation_blocks({"violence", "violence/graphic"})
    assert doc.moderation_blocks({"violence", "violence_graphic"})
    assert doc.moderation_blocks({"sexual"})
    assert doc.moderation_blocks(set())  # flagged without a category: block


def test_moderation_finding_is_review_for_documentary_violence(settings):
    from kids_story_factory.models import ModerationResult
    from kids_story_factory.quality.safety import SafetyChecker, SafetyReport

    class Moderation:
        name = "fake"

        def moderate(self, texts):
            return ModerationResult(flagged=True, categories={"violence": True}, provider="fake", model="m")

    ctx = ProductionContext.build(settings)
    ctx.providers.moderation = Moderation()
    checker = SafetyChecker(ctx)
    doc_report, kids_report = SafetyReport(target="t"), SafetyReport(target="t")
    checker._moderate(doc_report, ["o lobo abateu a presa"], _manifest(ContentType.DOCUMENTARY, ["hook"]), "s")
    checker._moderate(kids_report, ["o lobo abateu a presa"], _manifest(ContentType.KIDS, ["introduction"]), "s")
    assert not doc_report.blocked
    assert doc_report.score == pytest.approx(0.95)
    assert kids_report.blocked


@pytest.mark.parametrize(("severity", "doc_blocks"), [("medium", False), ("low", False), ("high", True)])
def test_documentary_reviewer_blocks_only_on_high_issues(settings, monkeypatch, severity, doc_blocks):
    # DOC001 (real run): the reviewer set safe=false for a single medium fact-check note on a line the producer
    # asked for, after setting safe=true for the same line on the previous run. Only "high" may block a documentary.
    from kids_story_factory.quality import safety

    class Output:
        data = {"safe": False, "score": 0.9, "issues": [{"category": "misinformation", "severity": severity,
                                                         "excerpt": "E o gato?", "explanation": "x"}]}

    monkeypatch.setattr(safety.StructuredTextService, "run", lambda self, *args, **kwargs: Output())
    checker = safety.SafetyChecker(ProductionContext.build(settings))
    doc, kids = safety.SafetyReport(target="t"), safety.SafetyReport(target="t")
    checker._llm_review(doc, "c", "documentary narration", documentary_input(),
                        _manifest(ContentType.DOCUMENTARY, ["hook"]), "s")
    checker._llm_review(kids, "c", "story narration", story_input(), _manifest(ContentType.KIDS, ["introduction"]), "s")
    assert doc.blocked is doc_blocks
    assert kids.blocked  # kids: an unsafe verdict always blocks, as before


def test_the_bare_unsafe_verdict_is_not_shown_to_the_operator():
    from kids_story_factory.app import services
    from kids_story_factory.models import QualityCheck

    manifest = _manifest(ContentType.DOCUMENTARY, ["hook"])
    manifest.quality.checks = [QualityCheck(check_type="script_safety", status="PASS", details={"findings": [
        {"layer": "llm_review", "category": "misinformation", "severity": "review", "source": "E o gato?",
         "detail": "Gatos foram domesticados."},
        {"layer": "llm_review", "category": "unsafe", "severity": "review", "source": "",
         "detail": "reviewer marked content unsafe"}]})]
    assert [n["excerpt"] for n in services.review_notes(manifest)] == ["E o gato?"]


def test_each_profile_scans_with_its_own_terms(settings):
    from kids_story_factory.quality.safety import SafetyChecker

    checker = SafetyChecker(ProductionContext.build(settings))
    text = "Os fósseis de Hell Creek mostram a morte da presa e o sangue quente dos mamíferos."
    assert not [f for f in checker.terms_for(ContentType.DOCUMENTARY).scan(text, "s") if f.severity == "block"]
    assert [f for f in checker.terms_for(ContentType.KIDS).scan(text, "s") if f.severity == "block"]
    assert checker.terms is checker.terms_for(ContentType.KIDS)  # the old property is the kids list


# ---------------------------------------------------------------------------------------------- cache keys


def test_kids_prompt_versions_exclude_documentary_prompts(settings):
    versions = _library(settings).versions()
    kids = profile_for(settings, ContentType.KIDS).prompt_versions(versions)
    assert not [k for k in kids if k.startswith(DOCUMENTARY_PROMPT_PREFIX)]
    assert kids == {k: v for k, v in versions.items() if not k.startswith(DOCUMENTARY_PROMPT_PREFIX)}
    assert profile_for(settings, ContentType.DOCUMENTARY).prompt_versions(versions) == versions


# ---------------------------------------------------------------------------------------------- YouTube


def test_documentary_metadata_is_a_normal_video(project):
    default = make_settings(project, mode="PRODUCTION")
    assert default.app.service_cta == ""  # the call to your own service ships switched off
    plain = build_metadata(_manifest(ContentType.DOCUMENTARY, ["hook", "closing"]), documentary_input(), default,
                           _library(default))
    assert "na sua empresa" not in plain.description

    settings = make_settings(project, overrides=SERVICE_ON, mode="PRODUCTION")
    meta = build_metadata(_manifest(ContentType.DOCUMENTARY, ["hook", "closing"]), documentary_input(), settings,
                          _library(settings))
    assert meta.made_for_kids is False
    assert meta.to_api_body()["status"]["selfDeclaredMadeForKids"] is False
    # when switched on, the description says this kind of video is a service on offer, before the marker
    assert meta.description.endswith(f"{settings.app.service_cta}\n\n{meta.marker}")
    assert "na sua empresa" in settings.app.service_cta
    assert meta.category_id == "27"
    assert meta.title == "Do Lobo ao Border Collie"  # no suffix, no dangling " | "
    assert "documentário" in meta.tags
    assert "história para dormir" not in meta.tags
    assert "A grande ideia: todo cachorro carrega um lobo dentro de si" in meta.description
    assert "anos" not in meta.description.split("A grande ideia")[0]  # no "for children aged X to Y"
    assert validate_metadata(meta) == []


def test_the_manifest_decides_what_is_published_not_the_current_row(project):
    # A documentary manifest is published as a documentary even if its row is later read as kids content
    settings = make_settings(project, mode="PRODUCTION")
    meta = build_metadata(_manifest(ContentType.DOCUMENTARY, ["hook", "closing"]), story_input(story_id="DOC01"),
                          settings, _library(settings))
    assert meta.made_for_kids is False
    assert meta.content_type == "DOCUMENTARY"


def test_made_for_kids_is_validated_in_both_directions():
    base = {"title": "T", "description": "D\n\nksf:x", "tags": [], "category_id": "27", "default_language": "pt-BR",
            "default_audio_language": "pt-BR", "privacy_status": "private", "contains_synthetic_media": True,
            "marker": "ksf:x"}
    wrong_doc = YouTubeMetadata(**base, made_for_kids=True, content_type="DOCUMENTARY")
    wrong_kids = YouTubeMetadata(**base, made_for_kids=False)
    assert "documentaries are not made for kids and must not be declared made for kids" in validate_metadata(wrong_doc)
    assert "children's channel content must be declared made for kids" in validate_metadata(wrong_kids)
    assert validate_metadata(YouTubeMetadata(**base, made_for_kids=False, content_type="DOCUMENTARY")) == []
