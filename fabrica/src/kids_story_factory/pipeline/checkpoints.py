"""Persistent checkpoints: per-story paths, manifest storage and artifact reuse checks."""

from __future__ import annotations

import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

import yaml

from kids_story_factory.config import Settings
from kids_story_factory.models import Manifest, StoryInput
from kids_story_factory.utils import (
    atomic_write_json,
    atomic_write_text,
    ensure_dir,
    read_json,
    safe_story_dirname,
    sha256_file,
    utc_now_iso,
)


@dataclass(frozen=True)
class StoryPaths:
    """Layout of output/stories/<story_id>/ (section 48)."""

    root: Path
    manifest_index: Path

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"

    @property
    def script(self) -> Path:
        return self.root / "script.json"

    @property
    def prompts(self) -> Path:
        return self.root / "prompts.json"

    @property
    def config_snapshot(self) -> Path:
        return self.root / "config_snapshot.yaml"

    @property
    def character_bible(self) -> Path:
        return self.root / "character_bible.json"

    @property
    def visual_bible(self) -> Path:
        return self.root / "visual_bible.json"

    @property
    def audio_dir(self) -> Path:
        return self.root / "audio"

    @property
    def images_dir(self) -> Path:
        return self.root / "images"

    @property
    def video_dir(self) -> Path:
        return self.root / "video"

    @property
    def thumbnail_dir(self) -> Path:
        return self.root / "thumbnail"

    @property
    def work_dir(self) -> Path:
        return self.root / "video" / "work"

    def scene_audio(self, scene_number: int) -> Path:
        return self.audio_dir / f"scene_{scene_number:03d}.mp3"

    def scene_image(self, scene_number: int) -> Path:
        return self.images_dir / f"scene_{scene_number:03d}.png"

    def scene_image_raw(self, scene_number: int) -> Path:
        return self.images_dir / "raw" / f"scene_{scene_number:03d}.png"

    @property
    def narration(self) -> Path:
        return self.audio_dir / "narration.wav"

    @property
    def mix(self) -> Path:
        return self.audio_dir / "final_mix.m4a"

    @property
    def final_video(self) -> Path:
        return self.video_dir / "final_video.mp4"

    @property
    def thumbnail(self) -> Path:
        return self.thumbnail_dir / "thumbnail.png"

    @property
    def thumbnail_raw(self) -> Path:
        return self.thumbnail_dir / "thumbnail_raw.png"

    def create(self) -> StoryPaths:
        for directory in (self.root, self.audio_dir, self.images_dir, self.images_dir / "raw", self.video_dir,
                          self.work_dir, self.thumbnail_dir, self.manifest_index.parent):
            ensure_dir(directory)
        return self


class ManifestStore:
    """Atomic manifest persistence. data/manifests/<id>.json is mirrored to output/stories/<id>/manifest.json."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def lock_for(self, story_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(story_id, threading.Lock())

    def paths(self, story_id: str) -> StoryPaths:
        name = safe_story_dirname(story_id)
        return StoryPaths(
            root=self.settings.path(self.settings.paths.output) / "stories" / name,
            manifest_index=self.settings.path(self.settings.paths.manifests) / f"{name}.json",
        )

    def exists(self, story_id: str) -> bool:
        return self.paths(story_id).manifest_index.exists()

    def load(self, story_id: str) -> Manifest | None:
        path = self.paths(story_id).manifest_index
        if not path.exists():
            return None
        return Manifest.model_validate(read_json(path))

    def save(self, manifest: Manifest) -> Path:
        paths = self.paths(manifest.story_id).create()
        manifest.updated_at = utc_now_iso()
        data = manifest.model_dump(mode="json")
        atomic_write_json(paths.manifest_index, data)
        atomic_write_json(paths.manifest, data)
        return paths.manifest_index

    def create(self, story: StoryInput, prompt_version: str) -> Manifest:
        manifest = Manifest(
            story_id=story.story_id,
            content_type=story.content_type,
            pipeline_version=self.settings.pipeline_version,
            prompt_version=prompt_version,
            title=story.title_seed,
            language=story.language,
            target_age={"min": story.age_min, "max": story.age_max},
            duration_target_seconds=story.duration_target_seconds,
            input=story.model_dump(mode="json"),
            input_hash=story.creative_hash(),
        )
        self.save(manifest)
        return manifest

    def list_ids(self) -> list[str]:
        directory = self.settings.path(self.settings.paths.manifests)
        if not directory.exists():
            return []
        return sorted(p.stem for p in directory.glob("*.json"))

    def write_config_snapshot(self, story_id: str) -> Path:
        paths = self.paths(story_id).create()
        snapshot = self.settings.effective_dict()
        snapshot["_snapshot_at"] = utc_now_iso()
        atomic_write_text(paths.config_snapshot, yaml.safe_dump(snapshot, sort_keys=False, allow_unicode=True))
        return paths.config_snapshot


def file_is_valid(path: Path | str | None, expected_hash: str | None = None, min_bytes: int = 1) -> bool:
    """A checkpointed artifact can be reused only if it exists, is non-empty and matches its recorded hash."""
    if not path:
        return False
    candidate = Path(path)
    if not candidate.exists() or candidate.stat().st_size < min_bytes:
        return False
    if expected_hash:
        return sha256_file(candidate) == expected_hash
    return True


def copy_if_different(source: Path, destination: Path) -> Path:
    ensure_dir(destination.parent)
    if destination.exists() and destination.stat().st_size == source.stat().st_size:
        if sha256_file(destination) == sha256_file(source):
            return destination
    tmp = destination.with_suffix(destination.suffix + ".tmp")
    shutil.copyfile(source, tmp)
    tmp.replace(destination)
    return destination
