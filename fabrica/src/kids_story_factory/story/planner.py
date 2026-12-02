"""Story length planning (section 9) and narrative beat allocation (section 8)."""

from __future__ import annotations

from dataclasses import dataclass

from kids_story_factory.config import Settings
from kids_story_factory.models import StoryInput
from kids_story_factory.profiles import KIDS_BEATS, Beat, narrator_wpm, profile_for

# Kids beats, kept under their historical names (each content type's beats live in profiles.py)
BEAT_DESCRIPTIONS: dict[str, str] = {b.name: b.description for b in KIDS_BEATS}
BEAT_ORDER = list(BEAT_DESCRIPTIONS)
# Relative weight of each beat in the story length.
BEAT_WEIGHTS = {b.name: b.weight for b in KIDS_BEATS}


@dataclass(frozen=True)
class DurationWindow:
    target_seconds: float
    min_seconds: float
    max_seconds: float

    def contains(self, seconds: float) -> bool:
        return self.min_seconds <= seconds <= self.max_seconds


@dataclass(frozen=True)
class StoryPlan:
    window: DurationWindow
    words_per_minute: float
    target_words: int
    min_words: int
    max_words: int
    scene_count: int
    words_per_scene: int
    beat_allocation: list[str]
    beats: tuple[Beat, ...] = KIDS_BEATS

    @property
    def words_per_second(self) -> float:
        return self.words_per_minute / 60.0

    def beats_text(self) -> str:
        lines = []
        for beat in self.beats:
            scenes = [str(i + 1) for i, b in enumerate(self.beat_allocation) if b == beat.name]
            if scenes:
                lines.append(f"- {beat.name}: {beat.description} (scenes {', '.join(scenes)})")
        return "\n".join(lines)


def duration_window(target_seconds: float, tolerance_ratio: float, min_tolerance_seconds: float = 0.0) -> DurationWindow:
    delta = max(target_seconds * tolerance_ratio, min_tolerance_seconds)
    return DurationWindow(target_seconds=target_seconds, min_seconds=round(target_seconds - delta, 3),
                          max_seconds=round(target_seconds + delta, 3))


def allocate_beats(scene_count: int, beats: tuple[Beat, ...] = KIDS_BEATS) -> list[str]:
    """Distribute the beats over N scenes proportionally to their weights, preserving order."""
    order = [b.name for b in beats]
    weights = {b.name: b.weight for b in beats}
    if scene_count <= 0:
        return []
    if scene_count < len(order):
        # Too few scenes: merge beats but keep opening and closing.
        picks = [round(i * (len(order) - 1) / max(scene_count - 1, 1)) for i in range(scene_count)]
        return [order[p] for p in picks]
    total_weight = sum(weights.values())
    counts = dict.fromkeys(order, 1)
    remaining = scene_count - len(order)
    shares = {beat: weights[beat] / total_weight * remaining for beat in order}
    for beat in order:
        counts[beat] += int(shares[beat])
    leftover = scene_count - sum(counts.values())
    for beat in sorted(order, key=lambda b: shares[b] - int(shares[b]), reverse=True)[:leftover]:
        counts[beat] += 1
    return [beat for beat in order for _ in range(counts[beat])]


def plan_story(story: StoryInput, settings: Settings, length_factor: float = 1.0,
               words_per_minute: float | None = None) -> StoryPlan:
    """`words_per_minute` overrides the configured pace, e.g. with the rate measured from real narration.

    Pace, scene length and beats come from the row's content profile (kids: the story settings)."""
    cfg = settings.story
    profile = profile_for(settings, story.content_type)
    window = duration_window(story.duration_target_seconds, cfg.duration_tolerance_ratio,
                             cfg.duration_tolerance_min_seconds)
    wpm = words_per_minute or narrator_wpm(settings, story)
    target_words = round(window.target_seconds / 60.0 * wpm * length_factor)
    scene_count = max(cfg.min_scenes, min(cfg.max_scenes, round(window.target_seconds / profile.seconds_per_scene)))
    return StoryPlan(
        window=window,
        words_per_minute=wpm,
        target_words=target_words,
        min_words=round(window.min_seconds / 60.0 * wpm * length_factor),
        max_words=round(window.max_seconds / 60.0 * wpm * length_factor),
        scene_count=scene_count,
        words_per_scene=max(15, round(target_words / scene_count)),
        beat_allocation=allocate_beats(scene_count, profile.beats),
        beats=profile.beats,
    )


def adjustment_factor(measured_seconds: float, target_seconds: float) -> float:
    """How much to scale narration length; clamped so a single rewrite never overshoots wildly."""
    if measured_seconds <= 0:
        return 1.0
    return round(max(0.5, min(1.8, target_seconds / measured_seconds)), 3)


def estimate_seconds(word_count: int, words_per_minute: float) -> float:
    return word_count / (words_per_minute / 60.0) if words_per_minute > 0 else 0.0
