"""Licensed asset libraries (sections 17–18) and the final audio mix (section 22).

Priority: Narration > SFX > Music. Music is far below the voice, ducks under it and fades in/out.
Only assets with a documented license and commercial_use == true are ever used.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kids_story_factory.audio.audio_validator import validate_audio
from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger
from kids_story_factory.models import AudioInfo, Manifest
from kids_story_factory.pipeline.checkpoints import StoryPaths, file_is_valid
from kids_story_factory.utils import sha256_file, sha256_parts, utc_now_iso
from kids_story_factory.video.ffmpeg import (
    FFmpegTools,
    build_mix_cmd,
    build_music_bed_cmd,
    build_narration_timeline_cmd,
    probe,
    run_ffmpeg,
)
from kids_story_factory.video.scene_builder import Timeline

logger = get_logger(__name__)
REQUIRED_LICENSE_FIELDS = ("file", "source", "license", "commercial_use", "attribution_required")


class MixError(RuntimeError):
    pass


@dataclass
class LicensedAsset:
    id: str
    file: str
    source: str
    license: str
    commercial_use: bool
    attribution_required: bool
    attribution_text: str = ""
    moods: list[str] = field(default_factory=list)
    path: Path | None = None

    def as_record(self) -> dict[str, Any]:
        return {"id": self.id, "file": self.file, "source": self.source, "license": self.license,
                "commercial_use": self.commercial_use, "attribution_required": self.attribution_required,
                "attribution_text": self.attribution_text}


@dataclass
class AssetLibrary:
    path: Path
    assets: list[LicensedAsset] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> AssetLibrary:
        library = cls(path=path)
        if not path.exists():
            return library
        raw = json.loads(path.read_text(encoding="utf-8"))
        for entry in raw.get("assets", []):
            missing = [f for f in REQUIRED_LICENSE_FIELDS if f not in entry or entry[f] in ("", None)]
            file_path = path.parent / str(entry.get("file", ""))
            if missing:
                library.problems.append(f"{entry.get('file')}: missing license fields {missing}")
                continue
            if not file_path.exists():
                library.problems.append(f"{entry['file']}: file not found")
                continue
            library.assets.append(LicensedAsset(
                id=str(entry.get("id") or Path(entry["file"]).stem), file=str(entry["file"]), source=str(entry["source"]),
                license=str(entry["license"]), commercial_use=bool(entry["commercial_use"]),
                attribution_required=bool(entry["attribution_required"]),
                attribution_text=str(entry.get("attribution_text", "")),
                moods=[str(m).lower() for m in entry.get("moods", entry.get("tags", []))], path=file_path))
        return library

    def commercial_assets(self) -> list[LicensedAsset]:
        return [a for a in self.assets if a.commercial_use]

    def find_by_mood(self, mood: str) -> LicensedAsset | None:
        mood = (mood or "calm").lower().strip()
        candidates = self.commercial_assets()
        exact = [a for a in candidates if mood in a.moods or a.id == mood]
        if exact:
            return sorted(exact, key=lambda a: a.id)[0]
        fallback = [a for a in candidates if "calm" in a.moods]
        return sorted(fallback, key=lambda a: a.id)[0] if fallback else None

    def find(self, asset_id: str) -> LicensedAsset | None:
        return next((a for a in self.commercial_assets() if a.id == asset_id), None)


class AudioMixer:
    def __init__(self, settings: Settings, tools: FFmpegTools) -> None:
        self.settings = settings
        self.tools = tools

    def music_for(self, mood: str) -> LicensedAsset | None:
        library = AssetLibrary.load(self.settings.path(self.settings.music.library))
        for problem in library.problems:
            logger.warning("music library: %s", problem)
        return library.find_by_mood(mood)

    def sfx_cues(self, timeline: Timeline) -> list[tuple[LicensedAsset, float]]:
        if not self.settings.sfx.enabled:
            return []
        library = AssetLibrary.load(self.settings.path(self.settings.sfx.library))
        cues = []
        for scene in timeline.scenes:
            for sfx_id in scene.sound_effects[: self.settings.sfx.max_per_scene]:
                asset = library.find(sfx_id)
                if asset is None:
                    logger.warning("sound effect '%s' not in licensed library; skipped", sfx_id)
                    continue
                cues.append((asset, scene.audio_start + 0.4))
        return cues

    def render_hash(self, timeline: Timeline, music: LicensedAsset | None, sfx: list[tuple[LicensedAsset, float]],
                    manifest: Manifest) -> str:
        audio_hashes = [manifest.scene(s.scene_number).audio.file_hash for s in timeline.scenes]  # type: ignore[union-attr]
        bed = (self.settings.music.loop_crossfade_seconds, self.settings.music.music_loudness_lufs)
        return sha256_parts("mix-v2", timeline.as_dict(), audio_hashes, self.settings.audio.model_dump(),
                            music.as_record() if music else None, sha256_file(music.path) if music and music.path else None,
                            bed, [(a.id, t) for a, t in sfx], self.settings.video.audio_codec,
                            self.settings.video.audio_bitrate)

    def music_bed(self, music: LicensedAsset, total: float, output: Path) -> Path:
        """The track looped with crossfades to the story length and normalized, so any track sits at the same level."""
        track_seconds = probe(self.tools, music.path).duration  # type: ignore[arg-type]
        if track_seconds <= 0:
            raise MixError(f"music track {music.file} has no duration")
        run_ffmpeg(build_music_bed_cmd(
            self.tools, music=music.path, track_seconds=track_seconds, total=total,  # type: ignore[arg-type]
            crossfade=self.settings.music.loop_crossfade_seconds, loudness_lufs=self.settings.music.music_loudness_lufs,
            output=output, sample_rate=self.settings.video.audio_sample_rate,
        ), timeout=self.settings.video.ffmpeg_timeout_seconds, description="music bed")
        return output

    def mix(self, manifest: Manifest, mood: str, timeline: Timeline, paths: StoryPaths,
            music: LicensedAsset | None = None) -> AudioInfo:
        """Mix narration, SFX and music. `music` (e.g. a generated track) wins over the library lookup by mood."""
        audio_cfg, video_cfg = self.settings.audio, self.settings.video
        music = music or self.music_for(mood)
        if music is None and self.settings.music.required:
            raise MixError(f"no licensed commercial music found for mood '{mood}'")
        sfx = self.sfx_cues(timeline)
        render_hash = self.render_hash(timeline, music, sfx, manifest)
        current = manifest.audio
        if (current.validated and current.duration_check.get("render_hash") == render_hash
                and file_is_valid(current.mix_path) and file_is_valid(current.narration_path)):
            return current

        timeout = video_cfg.ffmpeg_timeout_seconds
        run_ffmpeg(build_narration_timeline_cmd(
            self.tools, scene_audio=[Path(s.audio) for s in timeline.scenes], starts=[s.audio_start for s in timeline.scenes],
            total=timeline.total_duration, output=paths.narration, sample_rate=video_cfg.audio_sample_rate,
        ), timeout=timeout, description="narration timeline")
        bed = self.music_bed(music, timeline.total_duration, paths.audio_dir / "music_bed.flac") if music else None
        run_ffmpeg(build_mix_cmd(
            self.tools, narration=paths.narration, total=timeline.total_duration, output=paths.mix,
            music=bed, music_volume_db=audio_cfg.music_volume_db,
            music_fade_in=audio_cfg.music_fade_in_seconds, music_fade_out=audio_cfg.music_fade_out_seconds,
            ducking=audio_cfg.music_ducking, sfx=[(a.path, t) for a, t in sfx if a.path],  # type: ignore[misc]
            sfx_volume_db=audio_cfg.sfx_volume_db, loudness_lufs=audio_cfg.loudness_target_lufs,
            true_peak_db=audio_cfg.true_peak_db, audio_codec=video_cfg.audio_codec,
            audio_bitrate=video_cfg.audio_bitrate, sample_rate=video_cfg.audio_sample_rate,
        ), timeout=timeout, description="audio mix")

        check = validate_audio(self.tools, paths.mix, expected_sample_rate=video_cfg.audio_sample_rate,
                               expected_duration=timeline.total_duration, duration_tolerance_ratio=0.02,
                               clipping_threshold_db=audio_cfg.clipping_threshold_db,
                               max_clipped_sample_ratio=audio_cfg.max_clipped_sample_ratio)
        if not check.ok:
            raise MixError(f"final mix invalid: {check.errors}")
        narration_seconds = sum(s.audio_duration for s in timeline.scenes)
        info = AudioInfo(
            narration_path=str(paths.narration), narration_duration_seconds=round(narration_seconds, 3),
            mix_path=str(paths.mix), mix_duration_seconds=round(check.duration, 3),
            music={**music.as_record(), "mood": mood} if music else None,
            sfx=[{**a.as_record(), "start": t} for a, t in sfx],
            duration_check={**current.duration_check, "render_hash": render_hash, "mixed_at": utc_now_iso(),
                            "mix_validation": check.as_dict()},
            total_characters=current.total_characters, validated=True,
        )
        if music is None:
            logger.warning("story %s: no licensed music for mood '%s'; narration-only mix", manifest.story_id, mood)
        return info
