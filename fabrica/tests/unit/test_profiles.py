"""Content profiles: kids stories behave exactly as before; documentaries get their own rules."""

from pathlib import Path

import pytest

from kids_story_factory.models import (
    CREATIVE_INPUT_FIELDS,
    ContentType,
    Manifest,
    Scene,
    ScriptCharacter,
    StoryScript,
)
from kids_story_factory.profiles import (
    DOCUMENTARY_BEATS,
    KIDS_BEATS,
    PROFILED_PROMPTS,
    enabled_profiles,
    profile_for,
)
from kids_story_factory.story.planner import allocate_beats, plan_story
from kids_story_factory.story.prompts import PromptLibrary
from kids_story_factory.story.validator import validate_script
from kids_story_factory.utils import sha256_json
from tests.conftest import documentary_input, make_settings, story_input

# ---------------------------------------------------------------------------------------------- creative hash


def test_kids_creative_hash_is_byte_for_byte_the_legacy_one():
    # The formula used before documentaries existed. If this changes, every unfinished kids story rewinds.
    story = story_input()
    legacy = sha256_json({field: getattr(story, field) for field in CREATIVE_INPUT_FIELDS})
    assert story.creative_hash() == legacy


def test_documentary_fields_never_change_a_kids_hash():
    plain = story_input()
    with_doc_fields = story_input(hook="um gancho", key_facts="fatos", narrative_structure="x", audience="y",
                                  visual_direction="z")
    assert plain.creative_hash() == with_doc_fields.creative_hash()


@pytest.mark.parametrize("field", ["hook", "key_facts", "narrative_structure", "audience", "visual_direction"])
def test_documentary_hash_covers_every_documentary_field(field):
    assert documentary_input().creative_hash() != documentary_input(**{field: "outro valor"}).creative_hash()


def test_same_fields_different_content_type_hash_differently():
    shared = {k: getattr(documentary_input(), k) for k in CREATIVE_INPUT_FIELDS}
    kids = story_input(**shared)
    documentary = documentary_input(**shared)
    assert kids.creative_hash() != documentary.creative_hash()


def test_rows_and_manifests_written_before_documentaries_are_kids():
    assert story_input().content_type is ContentType.KIDS
    assert story_input().is_kids
    legacy = Manifest.model_validate({"story_id": "001", "pipeline_version": "1", "prompt_version": "1"})
    assert legacy.content_type is ContentType.KIDS


# ---------------------------------------------------------------------------------------------- profiles


def test_kids_profile_mirrors_the_existing_settings(settings):
    kids = profile_for(settings, ContentType.KIDS)
    assert kids.worksheet == settings.google_sheets.worksheet
    assert kids.made_for_kids is True
    assert kids.wpm_for("pt-BR") == settings.story.wpm_for("pt-BR")
    assert kids.seconds_per_scene == settings.story.seconds_per_scene
    assert kids.music_prompt_template == settings.music.generation.prompt_template
    assert kids.youtube_title_suffix == settings.youtube.title_suffix
    assert kids.youtube_default_tags == settings.youtube.default_tags
    assert kids.safety_terms_file == settings.quality.safety_terms_file
    assert all(kids.prompt(name) == name for name in PROFILED_PROMPTS)
    assert profile_for(settings, None) == kids


def test_documentary_is_never_made_for_kids_nor_labelled_as_a_bedtime_story(project):
    # Even with every kids default switched on, a documentary stays a normal (not made for kids) video
    settings = make_settings(project, {"youtube": {"made_for_kids": True, "playlist_id": "PL-KIDS"}})
    doc = profile_for(settings, ContentType.DOCUMENTARY)
    assert doc.made_for_kids is False
    assert doc.youtube_playlist_id != "PL-KIDS"
    assert doc.youtube_title_suffix != settings.youtube.title_suffix
    kids_tags = {t.lower() for t in settings.youtube.default_tags}
    assert not kids_tags & {t.lower() for t in doc.youtube_default_tags}
    assert doc.youtube_category_id == "27"
    # The AI disclosure is neutral and is inherited when the documentary section leaves it empty
    assert doc.youtube_ai_disclosure == settings.youtube.ai_disclosure


def test_prompt_names_per_profile(settings):
    doc = profile_for(settings, ContentType.DOCUMENTARY)
    assert doc.prompt("story_generation") == "documentary_story_generation"
    with pytest.raises(KeyError):
        doc.prompt("story_generatoin")


def test_every_documentary_prompt_exists_and_its_beats_match_the_profile(project):
    library = PromptLibrary.load(project / "config" / "prompts.yaml")
    doc_prompts = [f"documentary_{name}" for name in PROFILED_PROMPTS]
    missing = [name for name in doc_prompts if name not in library.specs]
    assert not missing, f"prompts.yaml lacks {missing}"

    def beat_enum(name: str) -> list[str]:
        return library.get(name).output_schema["properties"]["scenes"]["items"]["properties"]["beat"]["enum"]

    assert beat_enum("documentary_story_generation") == [b.name for b in DOCUMENTARY_BEATS]
    assert beat_enum("documentary_story_length_adjustment") == [b.name for b in DOCUMENTARY_BEATS]
    assert beat_enum("story_generation") == [b.name for b in KIDS_BEATS]


def test_every_profile_style_and_safety_file_exist(settings):
    from kids_story_factory.quality.safety import SafetyTerms
    from kids_story_factory.visual.visual_bible import StyleLibrary

    styles = StyleLibrary.load(settings.config_dir / "styles.yaml")
    for profile in enabled_profiles(settings):
        assert not profile.default_style or profile.default_style in styles.styles, profile.content_type
        terms = SafetyTerms.load(settings.path(profile.safety_terms_file))
        assert terms.categories, profile.content_type


def test_documentary_safety_terms_let_science_vocabulary_through(settings):
    from kids_story_factory.quality.safety import SafetyTerms

    doc = SafetyTerms.load(settings.path(profile_for(settings, "DOCUMENTARY").safety_terms_file))
    kids = SafetyTerms.load(settings.path(profile_for(settings, "KIDS").safety_terms_file))
    science = ("O lobo é um predador de sangue quente. A olho nu, os fósseis de Hell Creek mostram a morte "
               "da presa, e a seleção sexual explica a cauda; o rato-toupeira-pelado vive em túneis.")
    assert not [f for f in doc.scan(science, "t") if f.severity == "block"]
    assert [f for f in kids.scan(science, "t") if f.severity == "block"]  # the kids list is rightly stricter
    assert [f for f in doc.scan("uma cena gore com sangue jorrando", "t") if f.severity == "block"]


def test_continuity_rules_per_profile(settings):
    base = settings_styles_continuity(settings)
    assert profile_for(settings, "KIDS").continuity_rules(base) == base
    doc_rules = profile_for(settings, "DOCUMENTARY").continuity_rules(base)
    assert "no extra people or creatures" not in doc_rules.lower()
    assert "anatomically and historically accurate" in doc_rules
    assert "No text, letters, numbers, logos" in doc_rules  # the other rules survive


def settings_styles_continuity(settings) -> str:
    from kids_story_factory.visual.visual_bible import StyleLibrary

    return StyleLibrary.load(settings.config_dir / "styles.yaml").continuity_rules


def test_describe_mood_per_profile(settings):
    doc = profile_for(settings, "DOCUMENTARY")
    assert "wonder" in doc.describe_mood("documentary")
    assert doc.describe_mood("") == doc.describe_mood("documentary")
    assert doc.describe_mood("  Tense Orchestral Chase ") == "tense orchestral chase"  # free text passes through


# ---------------------------------------------------------------------------------------------- config


def test_documentary_tab_must_differ_from_the_kids_tab(project):
    with pytest.raises(ValueError, match="different tab"):
        make_settings(project, {"documentary": {"worksheet": "stories"}})


def test_documentary_age_range_is_validated(project):
    with pytest.raises(ValueError, match="min_age"):
        make_settings(project, {"documentary": {"min_age": 50, "max_age": 10}})


def test_documentary_can_be_disabled(project):
    settings = make_settings(project, {"documentary": {"enabled": False}})
    assert [p.content_type for p in enabled_profiles(settings)] == [ContentType.KIDS]


# ---------------------------------------------------------------------------------------------- planning


def test_kids_plan_is_unchanged(settings):
    plan = plan_story(story_input(duration_minutes=8), settings)
    assert plan.scene_count == round(480 / settings.story.seconds_per_scene)
    assert plan.words_per_minute == settings.story.wpm_for("pt-BR")
    assert plan.beat_allocation[0] == "introduction"
    assert plan.beat_allocation[-1] == "calm_closing"
    assert "calm_closing:" in plan.beats_text()
    assert "hook:" not in plan.beats_text()


def test_documentary_plan_uses_the_documentary_pace_scenes_and_beats(settings):
    plan = plan_story(documentary_input(duration_minutes=10), settings)
    assert plan.words_per_minute == settings.documentary.words_per_minute["pt-BR"]
    assert plan.scene_count == round(600 / settings.documentary.seconds_per_scene)
    assert plan.beat_allocation[0] == "hook"
    assert plan.beat_allocation[-1] == "closing"
    assert "investigation:" in plan.beats_text()
    assert "calm_closing" not in plan.beats_text()


@pytest.mark.parametrize("scene_count", range(3, 41))
def test_documentary_beats_keep_their_order_hook_first_closing_last(scene_count):
    order = [b.name for b in DOCUMENTARY_BEATS]
    beats = allocate_beats(scene_count, DOCUMENTARY_BEATS)
    assert len(beats) == scene_count
    assert beats[0] == "hook"
    assert beats[-1] == "closing"
    assert [order.index(b) for b in beats] == sorted(order.index(b) for b in beats)
    if scene_count >= len(order):
        assert set(beats) == set(order)
        # Investigation carries the content: it gets the most scenes
        assert beats.count("investigation") == max(beats.count(b) for b in order)
        # The hook is a 20-second cold open and the closing a last line: never a whole chapter
        assert beats.count("hook") == 1
        assert beats.count("closing") == 1


# ---------------------------------------------------------------------------------------------- script validation


def _script(beats: list[str]) -> StoryScript:
    narration = "Esse olhar tem milhões de anos e conta uma história que você nunca ouviu antes sobre os lobos."
    return StoryScript(
        title="Do Lobo ao Border Collie", logline="Como o lobo virou o melhor amigo do homem.",
        moral="todo cachorro carrega um lobo dentro de si", opening=narration,
        characters=[ScriptCharacter(name="Nina", role="protagonist", species="Border Collie", short_description="x")],
        scenes=[Scene(scene_number=i + 1, beat=beat, purpose="p", narration=narration, emotion="curiosity",
                      visual_description="Nina staring at sheep on a hill", characters=["Nina"],
                      environment="Scottish hills", composition="close-up", estimated_duration_seconds=8)
                for i, beat in enumerate(beats)],
        ending=narration)


def _beat_errors(report) -> list[str]:
    return [e for e in report.errors if "beat" in e or "scene must" in e]


def test_documentary_script_with_documentary_beats_passes_the_beat_rules(settings):
    story = documentary_input()
    beats = allocate_beats(8, DOCUMENTARY_BEATS)
    report = validate_script(_script(beats), story, plan_story(story, settings), settings)
    assert not _beat_errors(report)


def test_documentary_script_rejects_kids_beats_with_a_clear_message(settings):
    story = documentary_input()
    report = validate_script(_script(["introduction", "discovery", "calm_closing"]), story,
                             plan_story(story, settings), settings)
    assert any("unknown narrative beats" in e for e in report.errors)
    assert "last scene must be the closing beat" in report.errors
    assert "first scene must be the hook beat" in report.errors


def test_kids_script_keeps_its_exact_beat_messages(settings):
    story = story_input()
    report = validate_script(_script(["discovery", "resolution", "resolution"]), story, plan_story(story, settings),
                             settings)
    assert "last scene must be the calm_closing beat" in report.errors
    assert "first scene must be an introduction" in report.errors


def test_unknown_beat_is_an_error_not_a_crash(settings):
    story = story_input()
    report = validate_script(_script(["introduction", "made_up_beat", "calm_closing"]), story,
                             plan_story(story, settings), settings)
    assert any("unknown narrative beats ['made_up_beat']" in e for e in report.errors)


def test_profiles_module_has_no_stray_prompt_files():
    # Guard: the documentary prompts live in the single versioned prompts.yaml, never in a side file
    config = Path(__file__).resolve().parents[2] / "config"
    assert not list(config.glob("*documentary*prompt*"))
