"""Scene prompts name their cast — and say plainly when a scene has nobody in it (story 006 bug: the empty
establishing shot of a cozy living room came back with a family of bears playing with the puzzle)."""

from kids_story_factory.models import CharacterBible, CharacterProfile, Scene, VisualBible
from kids_story_factory.story.prompts import PromptLibrary
from kids_story_factory.visual.prompt_builder import ImagePromptBuilder


def _scene(characters: list[str]) -> Scene:
    return Scene(scene_number=1, beat="introduction", purpose="p", narration="Era uma tarde tranquila.",
                 emotion="calm", visual_description="A peaceful living room with a puzzle on a low table",
                 characters=characters, environment="living room, late afternoon", composition="wide",
                 estimated_duration_seconds=6)


def _bible() -> CharacterBible:
    return CharacterBible(characters=[CharacterProfile(
        name="Bela", role="protagonist", species="human", age_appearance="5-year-old", fur="wavy brown hair",
        eyes="brown", clothing="light blue dress", body="small", personality="curious",
        visual_signature=["yellow hair clip"])])


def _visual() -> VisualBible:
    return VisualBible(style_key="s", label="s", art_direction="3D", palette="warm", lighting="soft", composition="c",
                       lens="35mm", depth_of_field="shallow", proportions="round", detail_level="rich",
                       backgrounds="soft", expressions="gentle", atmosphere="cozy", negative="no text")


def _builder(project) -> ImagePromptBuilder:
    return ImagePromptBuilder(PromptLibrary.load(project / "config" / "prompts.yaml"), "rules")


def test_scene_without_characters_forbids_inventing_any(project):
    prompt = _builder(project).scene_prompt(_scene([]), _visual(), _bible())
    assert "NOBODY is in this scene" in prompt.text
    assert "no people, no animals, no creatures" in prompt.text
    assert prompt.characters == ()


def test_scene_with_characters_describes_them(project):
    prompt = _builder(project).scene_prompt(_scene(["Bela"]), _visual(), _bible(), reference_names=["Bela"])
    assert "yellow hair clip" in prompt.text
    assert "NOBODY" not in prompt.text
    assert prompt.characters == ("Bela",)
