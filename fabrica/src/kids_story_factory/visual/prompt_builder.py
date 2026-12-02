"""Image prompt assembly (section 12): VISUAL BIBLE + CHARACTER BIBLE + SCENE + ENVIRONMENT + EMOTION +
COMPOSITION + CONTINUITY RULES. Prompts are rendered from versioned templates, never inline strings."""

from __future__ import annotations

from dataclasses import dataclass

from kids_story_factory.models import CharacterBible, CharacterProfile, Scene, StoryScript, VisualBible
from kids_story_factory.profiles import KIDS_EMPTY_SCENE_CAST, ContentProfile
from kids_story_factory.story.prompts import PromptLibrary
from kids_story_factory.utils import sha256_text

# Kids establishing shots have no cast (the text and its reason live in profiles.py)
EMPTY_SCENE_CAST = KIDS_EMPTY_SCENE_CAST
KIDS_KEY_BEAT = "discovery"


@dataclass(frozen=True)
class BuiltPrompt:
    text: str
    prompt_name: str
    prompt_version: str
    characters: tuple[str, ...]

    @property
    def hash(self) -> str:
        return sha256_text(self.text)


class ImagePromptBuilder:
    def __init__(self, prompts: PromptLibrary, continuity_rules: str, profile: ContentProfile | None = None) -> None:
        """Without a profile the builder is the kids one, exactly as before documentaries existed."""
        self.prompts = prompts
        self.profile = profile
        self.continuity_rules = profile.continuity_rules(continuity_rules) if profile else continuity_rules
        self.empty_scene_cast = profile.empty_scene_cast if profile else EMPTY_SCENE_CAST
        self.key_beat = profile.key_beat if profile else KIDS_KEY_BEAT

    def _prompt_name(self, name: str) -> str:
        return self.profile.prompt(name) if self.profile else name

    @staticmethod
    def scene_characters(scene: Scene, bible: CharacterBible) -> list[CharacterProfile]:
        profiles = []
        for name in scene.characters:
            profile = bible.get(name)
            if profile is not None and profile not in profiles:
                profiles.append(profile)
        return profiles

    @staticmethod
    def reference_note(names: list[str]) -> str:
        if not names:
            return "None."
        listed = "; ".join(f"image {i + 1} is the model sheet of {n}" for i, n in enumerate(names))
        return (f"The attached reference images are canonical character model sheets: {listed}. "
                "Reproduce these characters with exactly the same design, colors, clothing and proportions, "
                "but pose, expression, lighting and framing follow this scene. Do not copy the sheet layout "
                "or its plain background.")

    def scene_prompt(self, scene: Scene, visual_bible: VisualBible, bible: CharacterBible,
                     reference_names: list[str] | None = None) -> BuiltPrompt:
        name = self._prompt_name("scene_image")
        spec = self.prompts.get(name)
        profiles = self.scene_characters(scene, bible)
        character_text = "\n".join(f"- {p.to_prompt_text()}" for p in profiles) or self.empty_scene_cast
        _, text = self.prompts.render(name, {
            "visual_bible": visual_bible.to_prompt_text(),
            "character_bible": character_text,
            "scene_number": scene.scene_number,
            "visual_description": scene.visual_description,
            "environment": scene.environment,
            "emotion": scene.emotion,
            "composition": scene.composition,
            "reference_note": self.reference_note(reference_names or []),
            "continuity_rules": self.continuity_rules,
        })
        return BuiltPrompt(text=text.strip(), prompt_name=name, prompt_version=spec.version,
                           characters=tuple(p.name for p in profiles))

    def reference_prompt(self, profile: CharacterProfile, visual_bible: VisualBible) -> BuiltPrompt:
        name = self._prompt_name("character_reference")
        spec = self.prompts.get(name)
        _, text = self.prompts.render(name, {
            "visual_bible": visual_bible.to_prompt_text(),
            "character": profile.to_prompt_text(),
        })
        return BuiltPrompt(text=text.strip(), prompt_name=name, prompt_version=spec.version,
                           characters=(profile.name,))

    @staticmethod
    def thumbnail_key_scene(script: StoryScript, key_beat: str = KIDS_KEY_BEAT) -> Scene:
        return next((s for s in script.scenes if s.beat == key_beat), script.scenes[len(script.scenes) // 2])

    @classmethod
    def thumbnail_cast(cls, script: StoryScript, bible: CharacterBible,
                       companions: list[str] | None = None, key_beat: str = KIDS_KEY_BEAT) -> list[CharacterProfile]:
        """Everyone the thumbnail may show: the protagonist, every character of the key scene (its description
        names them) and the main companions. Each one gets its canonical bible entry and reference sheet, so no
        character is left to the image model's imagination."""
        names = [script.protagonist.name] if script.protagonist else []
        names += [*cls.thumbnail_key_scene(script, key_beat).characters, *(companions or [])]
        profiles: list[CharacterProfile] = []
        for name in names:
            profile = bible.get(name)
            if profile is not None and profile not in profiles:
                profiles.append(profile)
        return profiles

    def cast_for_thumbnail(self, script: StoryScript, bible: CharacterBible,
                           companions: list[str] | None = None) -> list[CharacterProfile]:
        """thumbnail_cast around this profile's key beat (kids: discovery; documentary: hook)."""
        return self.thumbnail_cast(script, bible, companions, self.key_beat)

    @staticmethod
    def _together_with(profiles: list[CharacterProfile], protagonist: str) -> str:
        others = [p.name for p in profiles if p.name != protagonist]
        return (" together with " + " and ".join(others)) if others else ""

    def titled_thumbnail_prompt(self, script: StoryScript, visual_bible: VisualBible, bible: CharacterBible, *,
                                title_text: str, language: str, max_lines: int = 3, text_side: str = "right",
                                feedback: str = "", companions: list[str] | None = None,
                                reference_names: list[str] | None = None) -> BuiltPrompt:
        name = self._prompt_name("thumbnail_titled_image")
        spec = self.prompts.get(name)
        protagonist = script.protagonist
        profiles = self.cast_for_thumbnail(script, bible, companions)
        key_scene = self.thumbnail_key_scene(script, self.key_beat)
        language_names = {"pt": "Brazilian Portuguese", "en": "English", "es": "Spanish"}
        _, text = self.prompts.render(name, {
            "visual_bible": visual_bible.to_prompt_text(),
            "character_bible": "\n".join(f"- {p.to_prompt_text()}" for p in profiles) or "- (protagonist)",
            "title": script.title,
            "protagonist_name": protagonist.name if protagonist else "the protagonist",
            "companions": self._together_with(profiles, protagonist.name if protagonist else ""),
            "environment": key_scene.environment,
            "key_element": key_scene.visual_description,
            "language_name": language_names.get(language.split("-")[0].lower(), language),
            "title_text": title_text,
            "text_side": text_side,
            "max_lines": max_lines,
            "reference_note": self.reference_note(reference_names or []),
            "feedback": f"\n    IMPORTANT CORRECTION FROM THE PREVIOUS ATTEMPT: {feedback}" if feedback else "",
            "continuity_rules": self.continuity_rules.replace(
                "No text, letters, numbers, logos, watermarks or UI elements anywhere in the image.",
                "No text other than the requested title; no logos, watermarks or UI elements."),
        })
        return BuiltPrompt(text=text.strip(), prompt_name=name, prompt_version=spec.version,
                           characters=tuple(p.name for p in profiles))

    def thumbnail_prompt(self, script: StoryScript, visual_bible: VisualBible, bible: CharacterBible,
                         text_side: str = "right", companions: list[str] | None = None,
                         reference_names: list[str] | None = None) -> BuiltPrompt:
        name = self._prompt_name("thumbnail_image")
        spec = self.prompts.get(name)
        protagonist = script.protagonist
        profiles = self.cast_for_thumbnail(script, bible, companions)
        key_scene = self.thumbnail_key_scene(script, self.key_beat)
        _, text = self.prompts.render(name, {
            "visual_bible": visual_bible.to_prompt_text(),
            "character_bible": "\n".join(f"- {p.to_prompt_text()}" for p in profiles) or "- (protagonist)",
            "title": script.title,
            "protagonist_name": protagonist.name if protagonist else "the protagonist",
            "companions": self._together_with(profiles, protagonist.name if protagonist else ""),
            "environment": key_scene.environment,
            "key_element": key_scene.visual_description,
            "text_side": text_side,
            "reference_note": self.reference_note(reference_names or []),
            "continuity_rules": self.continuity_rules,
        })
        return BuiltPrompt(text=text.strip(), prompt_name=name, prompt_version=spec.version,
                           characters=tuple(p.name for p in profiles))
