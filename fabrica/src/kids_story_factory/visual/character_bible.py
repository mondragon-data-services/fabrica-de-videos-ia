"""Character Bible (section 10, RF04): canonical visual descriptions reused in every image prompt."""

from __future__ import annotations

import json

from pydantic import ValidationError

from kids_story_factory.logging_config import get_logger
from kids_story_factory.models import CharacterBible, Manifest, StoryInput, StoryScript
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import profile_for
from kids_story_factory.story.structured import SchemaValidationError, StructuredOutput, StructuredTextService
from kids_story_factory.story.validator import find_forbidden_references

logger = get_logger(__name__)


class CharacterBibleError(RuntimeError):
    pass


def validate_bible(bible: CharacterBible, script: StoryScript, forbidden: list[str]) -> list[str]:
    errors = []
    expected = {c.name.strip().lower(): c for c in script.characters}
    got = {c.name.strip().lower() for c in bible.characters}
    missing = sorted(set(expected) - got)
    if missing:
        errors.append(f"missing characters: {missing}")
    extra = sorted(got - set(expected))
    if extra:
        errors.append(f"unknown characters (not in script): {extra}")
    for profile in bible.characters:
        if not profile.visual_signature:
            errors.append(f"{profile.name}: visual_signature is empty")
        script_char = expected.get(profile.name.strip().lower())
        if script_char and script_char.role != profile.role:
            errors.append(f"{profile.name}: role {profile.role} differs from script role {script_char.role}")
        hits = find_forbidden_references(profile.to_prompt_text(), forbidden)
        if hits:
            errors.append(f"{profile.name}: forbidden style/brand references {hits}")
    return errors


class CharacterBibleBuilder:
    PROMPT = "character_bible"

    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self.structured = StructuredTextService(ctx)

    def create(self, story: StoryInput, manifest: Manifest, *, stage: str = "create_character_bible"
               ) -> tuple[CharacterBible, StructuredOutput]:
        script = manifest.story_script
        profile = profile_for(self.ctx.settings, story.content_type)
        prompt = profile.prompt(self.PROMPT)
        variables: dict[str, object] = {
            "title": script.title,
            "logline": script.logline,
            "age_min": story.age_min,
            "age_max": story.age_max,
            "visual_style": manifest.visual_bible.label if manifest.visual_bible else story.visual_style,
            "protagonist": story.protagonist,
            "supporting_characters": story.supporting_characters or "none",
            "characters_json": json.dumps([c.model_dump() for c in script.characters], ensure_ascii=False),
            "scene_visuals": "\n".join(f"{s.scene_number}. {s.visual_description}" for s in script.scenes),
        }
        if not profile.is_kids:
            variables["visual_direction"] = story.visual_direction or "(none given)"
        feedback = None
        last_error = ""
        for _attempt in range(max(1, self.ctx.settings.story.max_script_attempts)):
            try:
                output = self.structured.run(prompt, variables, manifest=manifest, stage=stage, feedback=feedback)
                bible = CharacterBible.model_validate(output.data)
            except (SchemaValidationError, ValidationError) as exc:
                last_error = str(exc)
                feedback = f"- {last_error[:1000]}"
                continue
            errors = validate_bible(bible, script, self.ctx.styles.forbidden)
            if not errors:
                # Keep the script's exact name spelling as the canonical key.
                by_name = {c.name.strip().lower(): c.name for c in script.characters}
                for profile in bible.characters:
                    profile.name = by_name.get(profile.name.strip().lower(), profile.name)
                return bible, output
            last_error = "; ".join(errors)
            feedback = "\n".join(f"- {e}" for e in errors)
            if output.cached:
                self.ctx.cache.invalidate("text", output.input_hash, "json")
        raise CharacterBibleError(f"character bible generation failed: {last_error}")
