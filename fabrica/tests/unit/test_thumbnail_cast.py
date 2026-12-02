"""Thumbnail cast: every character the thumbnail shows gets its bible entry and model sheet (story 005 bug:
the dog Barto was named in the key scene but only one companion was described, so the AI invented a dog)."""

from kids_story_factory.models import CharacterBible, CharacterProfile, Scene, ScriptCharacter, StoryScript, VisualBible
from kids_story_factory.story.prompts import PromptLibrary
from kids_story_factory.visual.prompt_builder import ImagePromptBuilder


def _profile(name: str, role: str, species: str, fur: str) -> CharacterProfile:
    return CharacterProfile(name=name, role=role, species=species, age_appearance="friendly", fur=fur, eyes="brown",
                            clothing="none", body="small", personality="kind", visual_signature=[fur])


def _story() -> tuple[StoryScript, CharacterBible]:
    cast = ["Davi", "Papai Marcello", "Barto"]
    scenes = [Scene(scene_number=i + 1, beat=beat, purpose="p", narration="Era uma vez.", emotion="joy",
                    visual_description="Davi, Papai Marcello, and Barto stand near the yard door",
                    characters=cast, environment="living room", composition="wide", estimated_duration_seconds=5)
              for i, beat in enumerate(["introduction", "discovery", "resolution"])]
    script = StoryScript(title="Davi e o Grande Prêmio do Papai", logline="l", moral="m", opening="o", ending="e",
                         scenes=scenes, characters=[
                             ScriptCharacter(name="Davi", role="protagonist", species="human", short_description="boy"),
                             ScriptCharacter(name="Papai Marcello", role="supporting", species="human",
                                             short_description="dad"),
                             ScriptCharacter(name="Barto", role="supporting", species="dog", short_description="dog")])
    bible = CharacterBible(characters=[
        _profile("Davi", "protagonist", "human", "short dark-chocolate hair"),
        _profile("Papai Marcello", "supporting", "human", "short chestnut-brown hair"),
        _profile("Barto", "supporting", "Shetland sheepdog", "black-and-white fluffy coat")])
    return script, bible


def _visual() -> VisualBible:
    return VisualBible(style_key="s", label="s", art_direction="3D", palette="warm", lighting="soft", composition="c",
                       lens="35mm", depth_of_field="shallow", proportions="round", detail_level="rich",
                       backgrounds="soft", expressions="gentle", atmosphere="cozy", negative="no text")


def test_key_scene_characters_are_all_in_the_thumbnail_cast():
    script, bible = _story()
    cast = ImagePromptBuilder.thumbnail_cast(script, bible, companions=["Papai Marcello"])
    assert [p.name for p in cast] == ["Davi", "Papai Marcello", "Barto"]


def test_titled_thumbnail_prompt_describes_and_references_every_character(project):
    script, bible = _story()
    builder = ImagePromptBuilder(PromptLibrary.load(project / "config" / "prompts.yaml"), "rules")
    prompt = builder.titled_thumbnail_prompt(script, _visual(), bible, title_text=script.title, language="pt-BR",
                                             companions=["Papai Marcello"],
                                             reference_names=["Davi", "Papai Marcello", "Barto"])
    assert "Barto (supporting): friendly Shetland sheepdog" in prompt.text
    assert "black-and-white fluffy coat" in prompt.text
    assert "image 3 is the model sheet of Barto" in prompt.text
    assert "Davi together with Papai Marcello and Barto" in prompt.text
    assert prompt.characters == ("Davi", "Papai Marcello", "Barto")
