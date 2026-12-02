import copy

import pytest

from kids_story_factory.audio.tts import VoiceConfig, tts_hash
from kids_story_factory.providers.mock import MockTextProvider
from kids_story_factory.providers.openai_provider import to_strict_schema
from kids_story_factory.story.prompts import PromptError, PromptLibrary, render_template
from kids_story_factory.utils import sha256_json, sha256_parts


@pytest.fixture
def library(project):
    return PromptLibrary.load(project / "config" / "prompts.yaml")


def test_every_prompt_has_version_objective_template(library):
    for name, spec in library.specs.items():
        assert spec.version and spec.objective and spec.template, name
    for name in ("story_generation", "story_length_adjustment", "character_bible", "safety_review"):
        assert library.get(name).output_schema, name


def test_render_requires_all_variables():
    assert render_template("Hi {{ name }}!", {"name": "Lilo"}) == "Hi Lilo!"
    with pytest.raises(PromptError, match="missing template variables: name"):
        render_template("Hi {{ name }}", {})


def test_story_schema_accepts_mock_output_and_rejects_broken(library, settings):
    from kids_story_factory.story.generator import StoryGenerator
    from kids_story_factory.story.planner import plan_story
    from tests.conftest import story_input

    story = story_input()
    plan = plan_story(story, settings)
    variables = {"language": "pt-BR", "title_seed": story.title_seed, "theme": story.theme,
                 "protagonist": story.protagonist, "supporting_characters": story.supporting_characters,
                 "moral": story.moral, "scene_count": plan.scene_count, "words_per_scene": plan.words_per_scene,
                 "words_per_second": plan.words_per_second}
    data = MockTextProvider().generate_json(system="", user="", schema={}, schema_name="story_generation",
                                            variables=variables).data
    assert library.validate_output("story_generation", data) == []
    broken = copy.deepcopy(data)
    broken["scenes"][0]["beat"] = "explosion"
    del broken["title"]
    errors = library.validate_output("story_generation", broken)
    assert any("title" in e for e in errors) and any("explosion" in e for e in errors)
    assert StoryGenerator  # imported for coverage of module import


def test_strict_schema_requires_all_properties_and_strips_unsupported(library):
    strict = to_strict_schema(library.get("story_generation").output_schema)
    scene = strict["properties"]["scenes"]["items"]
    assert scene["additionalProperties"] is False
    assert set(scene["required"]) == set(scene["properties"])
    assert "minLength" not in strict["properties"]["title"]


def test_prompt_fingerprint_changes_with_content(library):
    before = library.fingerprint()
    spec = library.specs["scene_image"]
    library.specs["scene_image"] = spec.__class__(**{**spec.__dict__, "template": spec.template + "x"})
    assert library.fingerprint() != before


def test_hashes_are_stable_and_order_independent_for_dicts():
    assert sha256_json({"a": 1, "b": 2}) == sha256_json({"b": 2, "a": 1})
    assert sha256_parts("ab", "c") != sha256_parts("a", "bc")


def test_tts_hash_follows_spec_inputs():
    config = VoiceConfig("v1", "m1", {"stability": 0.5}, "mp3_44100_128", "pt-BR")
    base = tts_hash("Era uma vez", config)
    assert base == tts_hash("Era uma vez", config)
    assert base != tts_hash("Era uma vez.", config)
    assert base != tts_hash("Era uma vez", VoiceConfig("v2", "m1", {"stability": 0.5}, "mp3_44100_128", "pt-BR"))
    assert base != tts_hash("Era uma vez", VoiceConfig("v1", "m2", {"stability": 0.5}, "mp3_44100_128", "pt-BR"))
    assert base != tts_hash("Era uma vez", VoiceConfig("v1", "m1", {"stability": 0.6}, "mp3_44100_128", "pt-BR"))
    assert base != tts_hash("Era uma vez", VoiceConfig("v1", "m1", {"stability": 0.5}, "mp3_22050_32", "pt-BR"))
