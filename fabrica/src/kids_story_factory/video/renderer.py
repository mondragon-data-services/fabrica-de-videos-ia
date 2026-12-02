"""FFmpeg video renderer (RF09): Ken Burns clips -> transitions -> mux with the final mix -> validation."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Asset, Manifest, VideoInfo
from kids_story_factory.pipeline.checkpoints import StoryPaths, copy_if_different, file_is_valid
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.utils import sha256_file, sha256_parts, utc_now_iso
from kids_story_factory.video.ffmpeg import build_final_render_cmd, build_kenburns_clip_cmd, run_ffmpeg
from kids_story_factory.video.scene_builder import SceneTiming, Timeline
from kids_story_factory.video.validator import validate_video

logger = get_logger(__name__)


class RenderError(RuntimeError):
    pass


class VideoRenderer:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx

    def _clip_hash(self, timing: SceneTiming, image_hash: str) -> str:
        v = self.ctx.settings.video
        return sha256_parts("clip-v1", image_hash, timing.duration, timing.motion, v.width, v.height, v.fps,
                            v.supersample, v.max_zoom, v.pan_zoom, v.video_codec, v.preset, max(10, v.crf - 4))

    def _render_clip(self, timing: SceneTiming, image_hash: str, work_dir: Path) -> Path:
        v = self.ctx.settings.video
        clip_hash = self._clip_hash(timing, image_hash)
        cached = self.ctx.cache.path("clips", clip_hash, "mp4")
        if file_is_valid(cached, min_bytes=1024):
            return cached
        tmp = work_dir / f"clip_{timing.scene_number:03d}_{clip_hash[:12]}.tmp.mp4"
        run_ffmpeg(build_kenburns_clip_cmd(
            self.ctx.providers.ffmpeg, image=Path(timing.image), output=tmp, duration=timing.duration,
            motion=timing.motion["type"], width=v.width, height=v.height, fps=v.fps, supersample=v.supersample,
            max_zoom=v.max_zoom, pan_zoom=v.pan_zoom, codec=v.video_codec, preset=v.preset, crf=max(10, v.crf - 4),
        ), timeout=v.ffmpeg_timeout_seconds, description=f"ken burns clip scene {timing.scene_number}")
        cached.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, cached)
        return cached

    def render_hash(self, manifest: Manifest, timeline: Timeline) -> str:
        images = [manifest.scene(s.scene_number).image.file_hash for s in timeline.scenes]  # type: ignore[union-attr]
        mix_hash = sha256_file(Path(manifest.audio.mix_path)) if manifest.audio.mix_path else ""
        return sha256_parts("render-v1", timeline.as_dict(), images, mix_hash, self.ctx.settings.video.model_dump())

    def render(self, manifest: Manifest, timeline: Timeline, paths: StoryPaths, stage: str = "render_video") -> VideoInfo:
        v = self.ctx.settings.video
        tools = self.ctx.providers.ffmpeg
        if not manifest.audio.mix_path or not file_is_valid(manifest.audio.mix_path):
            raise RenderError("final audio mix is missing")
        render_hash = self.render_hash(manifest, timeline)
        current = manifest.video
        if current.validated and current.render_hash == render_hash and file_is_valid(current.path, current.file_hash):
            log_event(logger, "video already rendered and valid; reusing", story_id=manifest.story_id, stage=stage)
            return current

        image_hashes = {s.scene_number: manifest.scene(s.scene_number).image.file_hash  # type: ignore[union-attr]
                        for s in timeline.scenes}
        workers = max(1, min(4, (os.cpu_count() or 2) // 2))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"clip-{manifest.story_id}") as pool:
            clips = list(pool.map(lambda t: self._render_clip(t, image_hashes[t.scene_number], paths.work_dir),
                                  timeline.scenes))
        log_event(logger, f"{len(clips)} Ken Burns clips ready", story_id=manifest.story_id, stage=stage)

        tmp_output = paths.video_dir / "final_video.tmp.mp4"
        run_ffmpeg(build_final_render_cmd(
            tools, clips=clips, durations=timeline.durations, audio=Path(manifest.audio.mix_path), output=tmp_output,
            transition=v.transition, transition_seconds=v.transition_seconds, fps=v.fps, fade_in=v.fade_in_seconds,
            fade_out=v.fade_out_seconds, codec=v.video_codec, preset=v.preset, crf=v.crf, max_bitrate=v.max_bitrate,
            buffer_size=v.buffer_size, audio_codec=v.audio_codec, audio_bitrate=v.audio_bitrate,
            audio_sample_rate=v.audio_sample_rate,
        ), timeout=v.ffmpeg_timeout_seconds, description="final render")

        check = validate_video(tools, tmp_output, width=v.width, height=v.height, fps=v.fps,
                               expected_duration=timeline.total_duration, duration_tolerance=v.duration_tolerance_seconds,
                               video_codec="h264" if v.video_codec == "libx264" else v.video_codec,
                               audio_codec=v.audio_codec, timeout=v.ffmpeg_timeout_seconds)
        if not check.ok:
            raise RenderError(f"rendered video failed validation: {check.errors}")
        os.replace(tmp_output, paths.final_video)
        file_hash = sha256_file(paths.final_video)
        info = VideoInfo(path=str(paths.final_video), render_hash=render_hash, file_hash=file_hash,
                         duration_seconds=round(check.duration, 3), width=check.width, height=check.height,
                         fps=check.fps, video_codec=check.video_codec, audio_codec=check.audio_codec,
                         size_bytes=check.size_bytes, rendered_at=utc_now_iso(), validated=True,
                         validation=check.as_dict())
        asset = Asset(type="final_video", path=info.path, hash=file_hash, provider="ffmpeg", model="libx264",
                      pipeline_version=self.ctx.settings.pipeline_version, input_hash=render_hash,
                      size_bytes=check.size_bytes, metadata={"duration": info.duration_seconds})
        self.ctx.db.add_asset(manifest.story_id, asset.model_dump(mode="json"))
        copy_if_different(paths.final_video,
                          self.ctx.settings.path(self.ctx.settings.paths.output) / "videos" / f"{manifest.story_id}.mp4")
        return info
