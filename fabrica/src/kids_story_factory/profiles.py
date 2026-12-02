"""Content profiles: everything that differs between a kids story and a documentary, in one place.

Code never branches on the content type directly; it asks the profile (which prompt, which beats,
which voice, which YouTube defaults). The KIDS profile is built from the settings exactly as the
pipeline used them before documentaries existed, so kids stories behave byte-for-byte the same.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kids_story_factory.config import Settings, wpm_lookup
from kids_story_factory.models import ContentType, StoryInput


@dataclass(frozen=True)
class Beat:
    name: str
    description: str
    # Relative share of the running time
    weight: float


KIDS_BEATS: tuple[Beat, ...] = (
    Beat("introduction", "calm opening that sets the place and mood", 1.0),
    Beat("character_introduction", "meet the protagonist: personality, wish, daily life", 1.2),
    Beat("small_problem", "a small, relatable problem or wish appears", 1.0),
    Beat("discovery", "a discovery, clue or new friend", 1.3),
    Beat("attempt", "the protagonist tries to solve it", 1.5),
    Beat("small_challenge", "a gentle obstacle; mild, brief tension with comfort nearby", 1.2),
    Beat("resolution", "the problem is solved through kindness, cooperation or cleverness", 1.3),
    Beat("calm_closing", "quiet, cozy ending that winds down toward sleep; the moral is felt, not preached", 1.0),
)

# Science-communication arc. Hook and closing weigh 0: they always get exactly ONE scene (every beat gets one,
# and only weighted beats share the rest). With 0.6 the leftover rounding gave a 10-minute DOC001 a 70-second,
# two-scene hook, while its producer asked for 20 seconds. Investigation carries the content: it weighs most.
DOCUMENTARY_BEATS: tuple[Beat, ...] = (
    Beat("hook", "cold open: one striking image or fact that grabs attention at once; no greeting, no "
                 "'in this video', no channel talk", 0.0),
    Beat("question", "state the big question the video answers and why it is surprising (the curiosity gap)", 0.7),
    Beat("context", "what the viewer needs to know first: where, when and who, told concretely", 1.1),
    Beat("investigation", "follow the evidence step by step (fossils, genes, experiments, observation); "
                          "each scene closes on a smaller open question that pulls into the next", 3.0),
    Beat("turning_point", "the surprise that changes how we see the subject", 1.2),
    Beat("explanation", "the pieces come together: the mechanism explained with one concrete everyday analogy", 1.4),
    Beat("synthesis", "return to the opening image, now fully understood; state the takeaway", 1.0),
    Beat("closing", "a short, memorable last line that leaves the viewer curious, then one warm sentence "
                    "inviting the viewer to subscribe and like so they don't miss the next videos; no moralizing",
         0.0),
)

# Scene prompt text when no recurring character is on screen.
# Kids: an establishing shot has no cast. Without this, the image model populates the cozy scene with invented
# characters (story 006 got a family of bears around the puzzle table).
KIDS_EMPTY_SCENE_CAST = ("- NOBODY is in this scene: draw the empty place by itself, with no people, no animals, no "
                         "creatures and no toys or dolls posed as characters. Only the setting and its objects.")
# Documentary: the scene description itself says what is on screen (a wolf pack, a Neolithic camp, a fossil).
# Forbidding animals here would draw an empty tundra for "a wolf pack crossing the tundra".
DOCUMENTARY_EMPTY_SCENE_CAST = ("- No recurring character appears in this scene. Depict exactly what the scene "
                                "description asks for (landscape, animals, people or objects), accurately, "
                                "and nothing more.")

# Every prompt that exists per content type. A documentary uses "documentary_<name>" for each of these;
# tests/unit/test_profiles.py asserts every one of them is defined in config/prompts.yaml.
PROFILED_PROMPTS: tuple[str, ...] = (
    "story_generation",
    "story_length_adjustment",
    "character_bible",
    "safety_review",
    "scene_image",
    "character_reference",
    "thumbnail_image",
    "thumbnail_titled_image",
    "thumbnail_text_check",
    "youtube_description",
)
DOCUMENTARY_PROMPT_PREFIX = "documentary_"


@dataclass(frozen=True)
class ContentProfile:
    content_type: ContentType
    # Operator-facing names (the app shows these)
    label: str
    label_plural: str
    emoji: str
    worksheet: str
    made_for_kids: bool
    min_age: int
    max_age: int
    beats: tuple[Beat, ...]
    opening_beats: frozenset[str]
    closing_beat: str
    # The scene the thumbnail is built around, and the fallbacks when it has no image
    key_beat: str
    thumbnail_beats: tuple[str, ...]
    words_per_minute: dict[str, float]
    seconds_per_scene: float
    # "" = the style library's own default (kids: cinematic_3d_storybook)
    default_style: str
    # "" = the elevenlabs.voice_id chain (row > ELEVENLABS_DEFAULT_VOICE_ID > settings)
    default_voice_id: str
    default_music_mood: str
    safety_terms_file: str
    # Provider-moderation categories that only lower the safety score for this profile when they are the ONLY
    # ones flagged. Kids: none (any flag blocks). Documentary: plain "violence" (a wolf taking its prey);
    # "violence/graphic" and every other category still block.
    moderation_review_categories: frozenset[str]
    # How the safety reviewer and the logs name the narration
    narration_label: str
    music_prompt_template: str
    music_mood_descriptions: dict[str, str]
    empty_scene_cast: str
    # styles.yaml continuity_rules lines containing any of these are dropped for this profile...
    dropped_continuity_phrases: tuple[str, ...]
    # ...and these lines are added in their place
    extra_continuity_rules: tuple[str, ...]
    youtube_category_id: str
    youtube_playlist_id: str
    youtube_title_suffix: str
    youtube_title_suffix_by_language: dict[str, str]
    youtube_ai_disclosure: str
    youtube_ai_disclosure_by_language: dict[str, str]
    youtube_default_tags: list[str]
    youtube_default_tags_by_language: dict[str, list[str]]
    prompt_prefix: str = ""
    beat_names: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "beat_names", tuple(b.name for b in self.beats))

    @property
    def is_kids(self) -> bool:
        return self.content_type is ContentType.KIDS

    def prompt(self, name: str) -> str:
        """Name of the prompt this profile uses for the kids prompt `name`."""
        if name not in PROFILED_PROMPTS:
            raise KeyError(f"{name!r} is not a profiled prompt; add it to PROFILED_PROMPTS")
        return f"{self.prompt_prefix}{name}"

    def wpm_for(self, language: str) -> float:
        return wpm_lookup(self.words_per_minute, language)

    def beat(self, name: str) -> Beat:
        for beat in self.beats:
            if beat.name == name:
                return beat
        raise KeyError(f"{name!r} is not a {self.content_type.value} beat")

    def describe_mood(self, mood: str) -> str:
        key = (mood or self.default_music_mood).strip().lower()
        return self.music_mood_descriptions.get(key, key)

    def allows_age(self, age: int) -> bool:
        return self.min_age <= age <= self.max_age

    def prompt_versions(self, versions: dict[str, str]) -> dict[str, str]:
        """Prompt versions that can change this profile's output, for cache keys. Kids: every non-documentary
        prompt — exactly the set that existed before documentaries — so adding documentary prompts never
        invalidates a kids cache entry."""
        if self.is_kids:
            return {k: v for k, v in versions.items() if not k.startswith(DOCUMENTARY_PROMPT_PREFIX)}
        return dict(versions)

    def moderation_blocks(self, flagged_categories: set[str]) -> bool:
        """Whether a provider-moderation flag blocks. A flag without categories always blocks."""
        return not flagged_categories or not flagged_categories <= self.moderation_review_categories

    def continuity_rules(self, base: str) -> str:
        """styles.yaml continuity rules adapted to this profile (kids: unchanged)."""
        if not self.dropped_continuity_phrases and not self.extra_continuity_rules:
            return base
        lines = [line for line in base.splitlines()
                 if not any(phrase.lower() in line.lower() for phrase in self.dropped_continuity_phrases)]
        return "\n".join([*lines, *self.extra_continuity_rules])


def _kids(settings: Settings) -> ContentProfile:
    youtube = settings.youtube
    generation = settings.music.generation
    return ContentProfile(
        content_type=ContentType.KIDS,
        label="História infantil", label_plural="Histórias infantis", emoji="🌙",
        worksheet=settings.google_sheets.worksheet,
        made_for_kids=youtube.made_for_kids,
        min_age=0, max_age=12,
        beats=KIDS_BEATS,
        opening_beats=frozenset({"introduction", "character_introduction"}),
        closing_beat="calm_closing",
        key_beat="discovery",
        thumbnail_beats=("discovery", "resolution"),
        words_per_minute=settings.story.words_per_minute,
        seconds_per_scene=settings.story.seconds_per_scene,
        default_style="",
        default_voice_id="",
        default_music_mood="calm",
        safety_terms_file=settings.quality.safety_terms_file,
        moderation_review_categories=frozenset(),
        narration_label="story narration",
        music_prompt_template=generation.prompt_template,
        music_mood_descriptions=generation.mood_descriptions,
        empty_scene_cast=KIDS_EMPTY_SCENE_CAST,
        dropped_continuity_phrases=(),
        extra_continuity_rules=(),
        youtube_category_id=youtube.category_id,
        youtube_playlist_id=youtube.playlist_id,
        youtube_title_suffix=youtube.title_suffix,
        youtube_title_suffix_by_language=youtube.title_suffix_by_language,
        youtube_ai_disclosure=youtube.ai_disclosure,
        youtube_ai_disclosure_by_language=youtube.ai_disclosure_by_language,
        youtube_default_tags=youtube.default_tags,
        youtube_default_tags_by_language=youtube.default_tags_by_language,
    )


def _documentary(settings: Settings) -> ContentProfile:
    cfg = settings.documentary
    youtube = cfg.youtube
    return ContentProfile(
        content_type=ContentType.DOCUMENTARY,
        label="Documentário", label_plural="Documentários", emoji="🎓",
        worksheet=cfg.worksheet,
        # Never made for kids: that is the whole point of this content type (YouTube: normal video)
        made_for_kids=False,
        min_age=cfg.min_age, max_age=cfg.max_age,
        beats=DOCUMENTARY_BEATS,
        opening_beats=frozenset({"hook"}),
        closing_beat="closing",
        key_beat="hook",
        thumbnail_beats=("hook", "turning_point"),
        words_per_minute=cfg.words_per_minute,
        seconds_per_scene=cfg.seconds_per_scene,
        default_style=cfg.default_style,
        default_voice_id=cfg.voice_id,
        default_music_mood=cfg.default_music_mood,
        safety_terms_file=cfg.safety_terms_file,
        moderation_review_categories=frozenset({"violence"}),
        narration_label="documentary narration",
        music_prompt_template=cfg.music_prompt_template,
        music_mood_descriptions=cfg.music_mood_descriptions,
        empty_scene_cast=DOCUMENTARY_EMPTY_SCENE_CAST,
        # A documentary scene may show a herd, a crowd or a landscape full of animals
        dropped_continuity_phrases=("no extra people or creatures",),
        extra_continuity_rules=(
            "- Recurring characters listed for this scene keep their bible design. Any other animal, person or "
            "place appears only when the scene description asks for it, and is anatomically and historically "
            "accurate for its period.",
        ),
        youtube_category_id=youtube.category_id,
        # Never the kids playlist, tags or title suffix: a documentary must not be labelled as a bedtime story
        youtube_playlist_id=youtube.playlist_id,
        youtube_title_suffix=youtube.title_suffix,
        youtube_title_suffix_by_language=youtube.title_suffix_by_language,
        youtube_ai_disclosure=youtube.ai_disclosure or settings.youtube.ai_disclosure,
        youtube_ai_disclosure_by_language=youtube.ai_disclosure_by_language or settings.youtube.ai_disclosure_by_language,
        youtube_default_tags=youtube.default_tags,
        youtube_default_tags_by_language=youtube.default_tags_by_language,
        prompt_prefix=DOCUMENTARY_PROMPT_PREFIX,
    )


def profile_for(settings: Settings, content_type: ContentType | str | None) -> ContentProfile:
    kind = ContentType(content_type) if content_type else ContentType.KIDS
    return _kids(settings) if kind is ContentType.KIDS else _documentary(settings)


def enabled_profiles(settings: Settings) -> list[ContentProfile]:
    """Profiles whose sheet tab the pipeline reads, kids first."""
    profiles = [_kids(settings)]
    if settings.documentary.enabled:
        profiles.append(_documentary(settings))
    return profiles


def narrator_voice_id(settings: Settings, story: StoryInput) -> str:
    """Row voice_id > the content profile's narrator (documentaries) > ELEVENLABS_DEFAULT_VOICE_ID > settings.
    The last two are the kids narrator, so a documentary's own narrator must come before them."""
    profile = profile_for(settings, story.content_type)
    return (story.voice_id or profile.default_voice_id or settings.secrets.elevenlabs_default_voice_id
            or settings.elevenlabs.voice_id or "")


def narrator_wpm(settings: Settings, story: StoryInput) -> float:
    """Real pace of this story's narrator: the voice's own measured pace times its tempo when the voice is listed
    in elevenlabs.voices, otherwise the content profile's pace."""
    narrator = settings.elevenlabs.voices.get(narrator_voice_id(settings, story))
    profile_wpm = profile_for(settings, story.content_type).wpm_for(story.language)
    if narrator is None:
        return profile_wpm
    return round((narrator.words_per_minute or profile_wpm) * narrator.tempo, 1)
