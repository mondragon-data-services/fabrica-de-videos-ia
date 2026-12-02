"""Structural and editorial validation of a generated script."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from kids_story_factory.config import Settings
from kids_story_factory.models import StoryInput, StoryScript
from kids_story_factory.profiles import profile_for
from kids_story_factory.story.planner import StoryPlan, estimate_seconds
from kids_story_factory.utils import strip_accents, tokenize

_MARKUP = re.compile(r"(^|\s)[#*_`~]{1,3}\S|\[[^\]]*\]\(|<[^>]+>")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F000-\U0001F2FF]")
_STOPWORDS = {
    "pt": {"o", "a", "e", "de", "que", "um", "uma", "com", "para", "ele", "ela", "não", "nao", "muito", "seu", "sua"},
    "en": {"the", "and", "a", "of", "to", "with", "he", "she", "was", "they", "his", "her", "it", "in"},
    "es": {"el", "la", "y", "de", "que", "un", "una", "con", "para", "no", "muy", "su"},
}


@dataclass
class ScriptValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    word_count: int = 0
    estimated_seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, object]:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings, "word_count": self.word_count,
                "estimated_seconds": round(self.estimated_seconds, 1)}

    def feedback(self) -> str:
        return "\n".join(f"- {e}" for e in self.errors)


def find_forbidden_references(text: str, forbidden: list[str]) -> list[str]:
    normalized = strip_accents(text).lower()
    return [term for term in forbidden if re.search(rf"(?<![a-z]){re.escape(strip_accents(term).lower())}(?![a-z])",
                                                   normalized)]


def _check_beats(report: ScriptValidationReport, script: StoryScript, story: StoryInput, settings: Settings) -> None:
    """The narrative arc of the row's content type: known beats, in order, opening and closing right."""
    profile = profile_for(settings, story.content_type)
    order = profile.beat_names
    unknown_beats = sorted({s.beat for s in script.scenes if s.beat not in order})
    if unknown_beats:
        report.errors.append(f"unknown narrative beats {unknown_beats}; use only {list(order)}")
    else:
        beat_positions = [order.index(s.beat) for s in script.scenes]
        if beat_positions != sorted(beat_positions):
            report.warnings.append("narrative beats are not in the recommended order")
    if not script.scenes:
        return
    if script.scenes[-1].beat != profile.closing_beat:
        report.errors.append(f"last scene must be the {profile.closing_beat} beat")
    if script.scenes[0].beat not in profile.opening_beats:
        report.errors.append("first scene must be an introduction" if profile.is_kids
                             else f"first scene must be the {' or '.join(sorted(profile.opening_beats))} beat")


def validate_script(script: StoryScript, story: StoryInput, plan: StoryPlan, settings: Settings,
                    forbidden_style_references: list[str] | None = None) -> ScriptValidationReport:
    report = ScriptValidationReport()
    report.word_count = script.word_count
    report.estimated_seconds = estimate_seconds(script.word_count, plan.words_per_minute)

    if not script.title.strip():
        report.errors.append("title is empty")
    if not script.moral.strip():
        report.errors.append("moral is empty")
    if not script.ending.strip():
        report.errors.append("ending is empty")

    protagonists = [c for c in script.characters if c.role == "protagonist"]
    if len(protagonists) != 1:
        report.errors.append(f"expected exactly one protagonist, found {len(protagonists)}")
    names = [c.name.strip().lower() for c in script.characters]
    if len(set(names)) != len(names):
        report.errors.append("character names must be unique")

    numbers = [s.scene_number for s in script.scenes]
    if numbers != list(range(1, len(numbers) + 1)):
        report.errors.append(f"scene_number must be sequential from 1 (got {numbers})")
    if not settings.story.min_scenes <= len(script.scenes) <= settings.story.max_scenes:
        report.errors.append(f"scene count {len(script.scenes)} outside "
                             f"{settings.story.min_scenes}-{settings.story.max_scenes}")
    elif len(script.scenes) != plan.scene_count:
        report.warnings.append(f"planned {plan.scene_count} scenes, got {len(script.scenes)}")

    _check_beats(report, script, story, settings)

    known = set(names)
    max_chars = settings.elevenlabs.max_characters_per_request
    forbidden = forbidden_style_references or []
    for scene in script.scenes:
        prefix = f"scene {scene.scene_number}"
        if not scene.narration.strip():
            report.errors.append(f"{prefix}: narration is empty")
        if len(scene.narration) > max_chars:
            report.errors.append(f"{prefix}: narration has {len(scene.narration)} chars (TTS limit {max_chars})")
        if _MARKUP.search(scene.narration) or _EMOJI.search(scene.narration):
            report.errors.append(f"{prefix}: narration must be plain spoken text (no markdown, tags or emojis)")
        unknown = [c for c in scene.characters if c.strip().lower() not in known]
        if unknown:
            report.errors.append(f"{prefix}: unknown characters {unknown}")
        if len(scene.sound_effects) > settings.sfx.max_per_scene:
            report.warnings.append(f"{prefix}: more than {settings.sfx.max_per_scene} sound effect(s)")
        visual_text = " ".join([scene.visual_description, scene.environment, scene.composition])
        hits = find_forbidden_references(visual_text, forbidden)
        if hits:
            report.errors.append(f"{prefix}: visual fields reference forbidden styles/brands {hits}")
        if scene.word_count < 8:
            report.errors.append(f"{prefix}: narration too short ({scene.word_count} words)")

    if report.word_count < plan.min_words * 0.6 or report.word_count > plan.max_words * 1.5:
        report.errors.append(f"total narration has {report.word_count} words; expected about {plan.target_words} "
                             f"({plan.min_words}-{plan.max_words})")
    elif not plan.min_words <= report.word_count <= plan.max_words:
        report.warnings.append(f"word count {report.word_count} outside planned {plan.min_words}-{plan.max_words}; "
                               "real duration will be measured after TTS")

    language = story.language.split("-")[0].lower()
    if language in _STOPWORDS:
        tokens = tokenize(script.full_narration)
        if tokens:
            own = sum(1 for t in tokens if t in _STOPWORDS[language]) / len(tokens)
            others = max((sum(1 for t in tokens if t in words) / len(tokens)
                          for lang, words in _STOPWORDS.items() if lang != language), default=0.0)
            if own < 0.04 or others > own * 1.5:
                report.errors.append(f"narration does not appear to be written in {story.language}")
    return report
