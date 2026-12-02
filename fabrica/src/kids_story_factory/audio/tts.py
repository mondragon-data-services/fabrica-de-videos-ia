"""Narration (RF06): one TTS request per scene, SHA256 cache, retries, FFprobe validation (sections 14–16)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from kids_story_factory.audio.audio_validator import validate_audio
from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Asset, Manifest, SceneAudioInfo, StoryInput
from kids_story_factory.pipeline.budget import BudgetExceeded
from kids_story_factory.pipeline.checkpoints import StoryPaths, copy_if_different, file_is_valid
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import ProviderError, call_with_retry
from kids_story_factory.profiles import narrator_voice_id, narrator_wpm
from kids_story_factory.story.planner import estimate_seconds
from kids_story_factory.utils import atomic_write_bytes, count_words, sha256_file, sha256_parts

logger = get_logger(__name__)


class NarrationError(RuntimeError):
    def __init__(self, message: str, failed_scenes: dict[int, str]) -> None:
        super().__init__(message)
        self.failed_scenes = failed_scenes


@dataclass(frozen=True)
class VoiceConfig:
    voice_id: str
    model_id: str
    voice_settings: dict[str, Any]
    output_format: str
    language: str
    tempo: float = 1.0  # > 1 = the generated audio is sped up (same pitch); see config.NarratorCfg

    @property
    def extension(self) -> str:
        return {"mp3": "mp3", "opus": "opus", "wav": "wav", "pcm": "pcm"}.get(self.output_format.split("_")[0], "bin")


def tts_hash(text: str, config: VoiceConfig, context: tuple[str, str] | None = None) -> str:
    """SHA256(text + voice_id + model_id + voice_settings + output_format) [+ stitching context]."""
    parts: list[Any] = [text, config.voice_id, config.model_id, config.voice_settings, config.output_format]
    if context:
        parts.append(list(context))
    if config.tempo != 1.0:  # only when set: every narration made before tempo existed keeps its hash
        parts.append(["tempo", config.tempo])
    return sha256_parts(*parts)


class VoiceGenerator:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx

    def voice_config(self, story: StoryInput) -> VoiceConfig:
        """The story's narrator (see narrator_voice_id) with the tempo configured for that voice."""
        cfg = self.ctx.settings.elevenlabs
        voice_id = narrator_voice_id(self.ctx.settings, story)
        if not voice_id:
            raise ProviderError("no voice_id configured for this story", provider="tts", retryable=False)
        narrator = cfg.voices.get(voice_id)
        return VoiceConfig(voice_id=voice_id, model_id=cfg.model_id,
                           voice_settings=cfg.voice_settings.model_dump(), output_format=cfg.output_format,
                           language=story.language, tempo=narrator.tempo if narrator else 1.0)

    def _apply_tempo(self, path: Path, tempo: float, char_starts: list[float] | None) -> list[float] | None:
        """Speed the narration up or down without changing its pitch, and move the caption timings with it."""
        from kids_story_factory.video.ffmpeg import run_ffmpeg

        tools = self.ctx.providers.ffmpeg
        faster = path.with_name(f"{path.stem}.tempo{path.suffix}")
        run_ffmpeg([tools.ffmpeg, "-hide_banner", "-y", "-i", str(path), "-filter:a", f"atempo={tempo:.4f}",
                    "-ar", str(self.ctx.settings.elevenlabs.expected_sample_rate), "-b:a", "128k", str(faster)],
                   timeout=300, description=f"narration tempo {tempo}")
        faster.replace(path)
        return [round(t / tempo, 4) for t in char_starts] if char_starts else char_starts

    def generate(self, text: str, voice_config: VoiceConfig, *, manifest: Manifest, out_path: Path,
                 previous_text: str | None = None, next_text: str | None = None, expected_seconds: float | None = None,
                 stage: str = "generate_audio") -> SceneAudioInfo:
        settings = self.ctx.settings
        stitching = settings.elevenlabs.supports_stitching(voice_config.model_id)
        context = (previous_text or "", next_text or "") if stitching else None
        key = tts_hash(text, voice_config, context)
        # The paid audio is cached as generated (tempo 1.0): changing a voice's tempo never pays for narration again
        raw_key = tts_hash(text, replace(voice_config, tempo=1.0), context)
        provider = self.ctx.providers.tts
        tools = self.ctx.providers.ffmpeg

        cached_bytes = self.ctx.cache.get_bytes("audio", raw_key, voice_config.extension)
        request_id = None
        char_starts: list[float] | None = None
        cached = cached_bytes is not None
        if cached:
            atomic_write_bytes(out_path, cached_bytes)
            timings = self.ctx.cache.get_json("audio_timings", raw_key)
            char_starts = timings.get("char_starts") if isinstance(timings, dict) else None
            self.ctx.costs.record(manifest, stage=stage, provider=provider.name, model=voice_config.model_id, units=0,
                                  unit_type="characters", usd=0.0, cached=True)
        else:
            estimate = self.ctx.costs.tts_cost(len(text))
            self.ctx.costs.check(manifest, estimate, stage)
            result = call_with_retry(
                lambda: provider.synthesize(text, voice_id=voice_config.voice_id, model_id=voice_config.model_id,
                                            voice_settings=voice_config.voice_settings,
                                            output_format=voice_config.output_format, language=voice_config.language,
                                            previous_text=previous_text if stitching else None,
                                            next_text=next_text if stitching else None),
                self.ctx.retry_policy, logger=logger, operation="tts", story_id=manifest.story_id, stage=stage)
            request_id = result.request_id
            billed_chars = result.character_cost if result.character_cost is not None else len(text)
            self.ctx.costs.record(manifest, stage=stage, provider=result.provider, model=result.model,
                                  units=billed_chars, unit_type="characters",
                                  usd=self.ctx.costs.tts_cost(billed_chars), request_id=request_id,
                                  estimated=result.character_cost is None)
            atomic_write_bytes(out_path, result.audio_bytes)
            # Cache immediately: a paid generation must never be paid for twice.
            self.ctx.cache.put_bytes("audio", raw_key, voice_config.extension, result.audio_bytes)
            char_starts = result.char_starts
            if char_starts:
                self.ctx.cache.put_json("audio_timings", raw_key, {"char_starts": char_starts})

        if voice_config.tempo != 1.0:
            char_starts = self._apply_tempo(out_path, voice_config.tempo, char_starts)

        expected_codec = "mp3" if voice_config.extension == "mp3" else None
        expected_rate = settings.elevenlabs.expected_sample_rate if voice_config.extension == "mp3" else None
        check = validate_audio(tools, out_path, expected_sample_rate=expected_rate, expected_codec=expected_codec,
                               expected_duration=expected_seconds,
                               duration_tolerance_ratio=settings.audio.scene_duration_tolerance_ratio,
                               clipping_threshold_db=settings.audio.clipping_threshold_db,
                               max_clipped_sample_ratio=settings.audio.max_clipped_sample_ratio,
                               duration_is_error=False)  # total length is enforced by the duration window
        if not check.ok:
            # Structurally broken audio (format, silence, clipping) is discarded so it can be regenerated.
            self.ctx.cache.invalidate("audio", raw_key, voice_config.extension)
            raise NarrationError(f"narration audio invalid: {check.errors}", {})

        info = SceneAudioInfo(path=str(out_path), hash=key, file_hash=sha256_file(out_path), characters=len(text),
                              duration_seconds=round(check.duration, 3), sample_rate=check.sample_rate,
                              codec=check.codec, provider=provider.name, model=voice_config.model_id,
                              voice_id=voice_config.voice_id, output_format=voice_config.output_format,
                              request_id=request_id, cached=cached, validated=True, validation=check.as_dict(),
                              char_starts=char_starts if char_starts and len(char_starts) == len(text) else None)
        asset = Asset(type="scene_audio", path=str(out_path), hash=info.file_hash, provider=provider.name,
                      model=voice_config.model_id, pipeline_version=settings.pipeline_version, input_hash=key,
                      size_bytes=out_path.stat().st_size, request_id=request_id, cached=cached,
                      metadata={"voice_id": voice_config.voice_id, "characters": len(text),
                                "duration": info.duration_seconds})
        self.ctx.db.add_asset(manifest.story_id, asset.model_dump(mode="json"))
        return info

    def scene_is_current(self, manifest: Manifest, scene_number: int, key: str) -> bool:
        info = manifest.scene(scene_number).audio
        return bool(info and info.validated and info.hash == key and file_is_valid(info.path, info.file_hash))

    def generate_all(self, manifest: Manifest, story: StoryInput, paths: StoryPaths,
                     stage: str = "generate_audio") -> None:
        script = manifest.story_script
        config = self.voice_config(story)
        stitching = self.ctx.settings.elevenlabs.supports_stitching(config.model_id)
        wpm = narrator_wpm(self.ctx.settings, story)
        scenes = script.scenes
        failures: dict[int, str] = {}
        budget_error: BudgetExceeded | None = None

        def job(index: int) -> SceneAudioInfo:
            scene = scenes[index]
            previous_text = scenes[index - 1].narration if index > 0 else None
            next_text = scenes[index + 1].narration if index + 1 < len(scenes) else None
            context = (previous_text or "", next_text or "") if stitching else None
            if self.scene_is_current(manifest, scene.scene_number, tts_hash(scene.narration, config, context)):
                return manifest.scene(scene.scene_number).audio  # type: ignore[return-value]
            expected = estimate_seconds(count_words(scene.narration), wpm) / config.voice_settings.get("speed", 1.0)
            return self.generate(scene.narration, config, manifest=manifest, out_path=paths.scene_audio(scene.scene_number),
                                 previous_text=previous_text, next_text=next_text, expected_seconds=expected, stage=stage)

        with ThreadPoolExecutor(max_workers=max(1, self.ctx.settings.concurrency.elevenlabs),
                                thread_name_prefix=f"tts-{manifest.story_id}") as pool:
            futures = {pool.submit(job, i): scenes[i].scene_number for i in range(len(scenes))}
            for future in as_completed(futures):
                number = futures[future]
                production = manifest.scene(number)
                try:
                    production.audio = future.result()
                    production.error = None
                    self.ctx.db.upsert_scene(manifest.story_id, number, audio_path=production.audio.path,
                                             duration=production.audio.duration_seconds,
                                             narration=scenes[number - 1].narration)
                    log_event(logger, f"scene {number} narration ready ({production.audio.duration_seconds:.1f}s, "
                                      f"cached={production.audio.cached})", story_id=manifest.story_id, stage=stage,
                              scene_number=number)
                    copy_if_different(Path(production.audio.path), self.ctx.settings.path(
                        self.ctx.settings.paths.output) / "audio" / manifest.story_id / Path(production.audio.path).name)
                except Exception as exc:  # noqa: BLE001 - keep successful scenes, retry only failures later
                    if isinstance(exc, BudgetExceeded):
                        budget_error = exc
                    failures[number] = str(exc)
                    production.error = str(exc)[:500]
                    log_event(logger, f"scene {number} narration failed: {exc}", 40, story_id=manifest.story_id,
                              stage=stage, scene_number=number)
        if budget_error is not None:
            raise budget_error
        if failures:
            raise NarrationError(f"{len(failures)} scene narration(s) failed: {sorted(failures)}", failures)
        manifest.audio.total_characters = sum(len(s.narration) for s in scenes)
