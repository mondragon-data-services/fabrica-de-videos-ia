"""Scene timeline (sections 19–21): duration from real narration audio + padding; slow motions; transitions.

For scene i with narration length a_i:
    d_i          = lead_in + a_i + tail          (+ fade_in on the first, + fade_out on the last scene)
    video_start_i = sum(d_j for j < i) - i * T    (consecutive clips overlap by the transition T)
    audio_start_i = video_start_i + lead_in (+ fade_in on the first scene)
Because tail >= T, a scene's image stays fully visible until its narration ends and narrations never overlap.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from kids_story_factory.config import Settings
from kids_story_factory.models import Manifest
from kids_story_factory.profiles import profile_for
from kids_story_factory.utils import sha256_text

CLOSING_MOTION = "slow_zoom_out"
# The kids closing beat; a documentary passes its own (profiles.ContentProfile.closing_beat)
KIDS_CLOSING_BEAT = "calm_closing"


@dataclass(frozen=True)
class SceneTiming:
    scene_number: int
    image: str
    audio: str
    audio_duration: float
    duration: float
    video_start: float
    audio_start: float
    transition: str
    motion: dict[str, str]
    sound_effects: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["sound_effects"] = list(self.sound_effects)
        return data


@dataclass(frozen=True)
class Timeline:
    scenes: tuple[SceneTiming, ...]
    transition: str
    transition_seconds: float
    total_duration: float

    @property
    def durations(self) -> list[float]:
        return [s.duration for s in self.scenes]

    def as_dict(self) -> dict[str, object]:
        return {"transition": self.transition, "transition_seconds": self.transition_seconds,
                "total_duration": self.total_duration, "scenes": [s.as_dict() for s in self.scenes]}


def choose_motion(story_id: str, index: int, beat: str, sequence: list[str],
                  closing_beat: str = KIDS_CLOSING_BEAT) -> dict[str, str]:
    if beat == closing_beat:
        motion = CLOSING_MOTION
    else:
        offset = int(sha256_text(story_id)[:4], 16) % max(1, len(sequence))
        motion = sequence[(index + offset) % len(sequence)]
    kind, _, direction = motion.rpartition("_")
    return {"type": motion, "direction": direction or motion, "family": kind or motion}


def build_timeline_from_durations(*, story_id: str, audio_durations: list[float], beats: list[str],
                                  images: list[str], audios: list[str], sound_effects: list[list[str]],
                                  settings: Settings, closing_beat: str = KIDS_CLOSING_BEAT) -> Timeline:
    video, audio = settings.video, settings.audio
    transition_seconds = video.transition_seconds if video.transition != "none" else 0.0
    count = len(audio_durations)
    timings: list[SceneTiming] = []
    cursor = 0.0
    for i, narration in enumerate(audio_durations):
        lead = audio.scene_lead_in_seconds + (video.fade_in_seconds if i == 0 else 0.0)
        tail = audio.scene_tail_seconds + (video.fade_out_seconds if i == count - 1 else 0.0)
        duration = round(lead + narration + tail, 3)
        timings.append(SceneTiming(
            scene_number=i + 1, image=images[i], audio=audios[i], audio_duration=round(narration, 3),
            duration=duration, video_start=round(cursor, 3), audio_start=round(cursor + lead, 3),
            transition=video.transition if i < count - 1 else "none",
            motion=choose_motion(story_id, i, beats[i], video.motion_sequence, closing_beat),
            sound_effects=tuple(sound_effects[i]),
        ))
        cursor += duration - (transition_seconds if i < count - 1 else 0.0)
    return Timeline(scenes=tuple(timings), transition=video.transition, transition_seconds=transition_seconds,
                    total_duration=round(cursor, 3))


def build_timeline(manifest: Manifest, settings: Settings) -> Timeline:
    script = manifest.story_script
    durations, images, audios = [], [], []
    for scene in script.scenes:
        production = manifest.scene(scene.scene_number)
        if production.audio is None:
            raise RuntimeError(f"scene {scene.scene_number} has no narration audio")
        durations.append(production.audio.duration_seconds)
        audios.append(production.audio.path)
        images.append(production.image.path if production.image else "")
    return build_timeline_from_durations(
        story_id=manifest.story_id, audio_durations=durations, beats=[s.beat for s in script.scenes],
        images=images, audios=audios, sound_effects=[s.sound_effects for s in script.scenes], settings=settings,
        closing_beat=profile_for(settings, manifest.content_type).closing_beat)
