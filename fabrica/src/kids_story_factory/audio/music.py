"""AI background music (Eleven Music): one instrumental track per mood (or per story), paid for once.

The raw track is cached by a hash of everything that shapes it (provider, model, prompt, length), so every later
story with the same mood reuses the file for free. The mixer loops and loudness-normalizes it under the narration.
"""

from __future__ import annotations

from kids_story_factory.audio.audio_validator import validate_audio
from kids_story_factory.audio.mixer import LicensedAsset
from kids_story_factory.logging_config import get_logger
from kids_story_factory.models import Asset, Manifest, StoryInput
from kids_story_factory.pipeline.checkpoints import StoryPaths
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import call_with_retry
from kids_story_factory.profiles import profile_for
from kids_story_factory.utils import atomic_write_bytes, sha256_file, sha256_parts

logger = get_logger(__name__)
STAGE = "generate_music"


class MusicGenerationError(RuntimeError):
    pass


class MusicComposer:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self.cfg = ctx.settings.music.generation

    def prompt(self, story: StoryInput) -> str:
        """Template and moods of the story's content profile (kids: music.generation, unchanged)."""
        profile = profile_for(self.ctx.settings, story.content_type)
        context = ""
        if self.cfg.scope == "story":
            context = self.cfg.story_context_template.format(theme=story.theme, setting=story.setting)
        return profile.music_prompt_template.format(mood=profile.describe_mood(story.music_mood), context=context,
                                                    age_min=story.age_min, age_max=story.age_max)

    def cache_key(self, story: StoryInput) -> str:
        provider = self.ctx.providers.music
        return sha256_parts("music-v1", provider.name if provider else "", self.cfg.model_id, self.prompt(story),
                            self.length_ms, self.cfg.force_instrumental, self.cfg.output_format)

    @property
    def length_ms(self) -> int:
        return int(round(self.cfg.track_seconds * 1000))

    def estimated_credits(self) -> int:
        return int(round(self.cfg.estimated_credits_per_minute * self.cfg.track_seconds / 60))

    def track(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> LicensedAsset | None:
        """The generated track for this story, or None when music comes only from the licensed library."""
        provider = self.ctx.providers.music
        if provider is None:
            return None
        prompt = self.prompt(story)
        key = self.cache_key(story)
        extension = self.cfg.output_format.split("_")[0]
        audio = self.ctx.cache.get_bytes("music", key, extension)
        cached = audio is not None
        request_id = None
        if cached:
            self.ctx.costs.record(manifest, stage=STAGE, provider=provider.name, model=self.cfg.model_id, units=0,
                                  unit_type="credits", usd=0.0, cached=True)
        else:
            self.ctx.costs.check(manifest, self.ctx.costs.tts_cost(self.estimated_credits()), STAGE)
            result = call_with_retry(
                lambda: provider.compose(prompt, length_ms=self.length_ms, model_id=self.cfg.model_id,
                                         force_instrumental=self.cfg.force_instrumental,
                                         output_format=self.cfg.output_format),
                self.ctx.retry_policy, logger=logger, operation="music", story_id=manifest.story_id, stage=STAGE)
            audio, request_id = result.audio_bytes, result.request_id
            billed = result.credit_cost if result.credit_cost is not None else self.estimated_credits()
            # ElevenLabs bills music from the same credit pool as the narration
            self.ctx.costs.record(manifest, stage=STAGE, provider=result.provider, model=result.model, units=billed,
                                  unit_type="credits", usd=self.ctx.costs.tts_cost(billed), request_id=request_id,
                                  estimated=result.credit_cost is None)
            # Cache immediately: a paid generation must never be paid for twice.
            self.ctx.cache.put_bytes("music", key, extension, audio)

        path = paths.audio_dir / f"music_{key[:16]}.{extension}"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(path, audio)
        # Mastered songs may touch 0 dBFS; the bed is loudness-normalized far below that, so only silence or a
        # broken file discards the (paid) track.
        check = validate_audio(self.ctx.providers.ffmpeg, path, expected_duration=self.cfg.track_seconds,
                               duration_tolerance_ratio=0.25, max_clipped_sample_ratio=0.05, duration_is_error=False)
        if not check.ok:
            self.ctx.cache.invalidate("music", key, extension)
            raise MusicGenerationError(f"generated music invalid: {check.errors}")

        mood = (story.music_mood or "calm").strip().lower()
        self.ctx.db.add_asset(manifest.story_id, Asset(
            type="music", path=str(path), hash=sha256_file(path), provider=provider.name, model=self.cfg.model_id,
            pipeline_version=self.ctx.settings.pipeline_version, input_hash=key, size_bytes=path.stat().st_size,
            request_id=request_id, cached=cached,
            metadata={"prompt": prompt, "mood": mood, "scope": self.cfg.scope, "duration": round(check.duration, 3)},
        ).model_dump(mode="json"))
        return LicensedAsset(
            id=f"{provider.name}_{self.cfg.model_id}_{key[:8]}", file=path.name,
            source=f"{provider.name}:{self.cfg.model_id} prompt_hash={key[:16]}", license=self.cfg.license,
            commercial_use=self.cfg.commercial_use, attribution_required=False, moods=[mood], path=path)
