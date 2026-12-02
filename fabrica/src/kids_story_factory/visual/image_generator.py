"""Scene image generation (RF07) with character reference sheets, hash cache and per-scene checkpoints.

Partial failures only regenerate the failed scenes (section 46).
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import (
    Asset,
    CharacterBible,
    CharacterProfile,
    ContentType,
    ImageResult,
    Manifest,
    Scene,
    SceneImageInfo,
    VisualBible,
)
from kids_story_factory.pipeline.budget import BudgetExceeded
from kids_story_factory.pipeline.checkpoints import StoryPaths, copy_if_different, file_is_valid
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import call_with_retry
from kids_story_factory.profiles import profile_for
from kids_story_factory.utils import atomic_write_bytes, sha256_file, sha256_parts, slugify, utc_now_iso
from kids_story_factory.visual.prompt_builder import BuiltPrompt, ImagePromptBuilder
from kids_story_factory.visual.validator import fit_cover, validate_image

logger = get_logger(__name__)


class ImageGenerationError(RuntimeError):
    def __init__(self, message: str, failed_scenes: dict[int, str]) -> None:
        super().__init__(message)
        self.failed_scenes = failed_scenes


@dataclass
class ReferenceSheet:
    name: str
    path: Path
    file_hash: str


class ImageGenerator:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        # Kids builder, kept for callers that have no manifest at hand
        self.builder = ImagePromptBuilder(ctx.prompts, ctx.styles.continuity_rules)
        self._builders: dict[ContentType, ImagePromptBuilder] = {}

    def builder_for(self, manifest: Manifest) -> ImagePromptBuilder:
        """The prompt builder of the story's content type (its prompts, continuity rules and key beat)."""
        kind = manifest.content_type
        if kind not in self._builders:
            self._builders[kind] = ImagePromptBuilder(self.ctx.prompts, self.ctx.styles.continuity_rules,
                                                      profile_for(self.ctx.settings, kind))
        return self._builders[kind]

    # -- helpers -------------------------------------------------------------

    def request_image(self, prompt: BuiltPrompt, *, size: str, quality: str, references: list[ReferenceSheet],
              manifest: Manifest, stage: str, cache_kind: str = "image") -> tuple[bytes, ImageResult | None, str, bool]:
        """Return (image bytes, provider result or None if cached, cache key, cached?)."""
        provider = self.ctx.providers.image
        use_edit = bool(references)
        model = self.ctx.settings.openai.edit_model if use_edit and provider.name == "openai" else provider.model
        key = sha256_parts(cache_kind, provider.name, model, size, quality, prompt.text,
                           [r.file_hash for r in references])
        cached = self.ctx.cache.get_bytes(cache_kind, key, "png")
        if cached is not None:
            self.ctx.costs.record(manifest, stage=stage, provider=provider.name, model=model, units=0,
                                  unit_type="images", usd=0.0, cached=True)
            return cached, None, key, True

        pricing = self.ctx.settings.pricing
        estimate = pricing.image_price(quality) + len(references) * pricing.openai_image_reference_input_per_image
        self.ctx.costs.check(manifest, estimate, stage)
        if use_edit:
            reference_bytes = [r.path.read_bytes() for r in references]
            result = call_with_retry(
                lambda: provider.edit(prompt.text, reference_images=reference_bytes, size=size, quality=quality),
                self.ctx.retry_policy, logger=logger, operation="image edit", story_id=manifest.story_id, stage=stage)
        else:
            result = call_with_retry(lambda: provider.generate(prompt.text, size=size, quality=quality),
                                     self.ctx.retry_policy, logger=logger, operation="image generation",
                                     story_id=manifest.story_id, stage=stage)
        measured = self.ctx.costs.image_usage_cost(result.text_input_tokens, result.image_input_tokens,
                                                   result.output_tokens)
        if measured is None:
            self.ctx.costs.record(manifest, stage=stage, provider=result.provider, model=result.model, units=1,
                                  unit_type="images", usd=estimate, request_id=result.request_id)
        else:
            tokens = (result.text_input_tokens or 0) + (result.image_input_tokens or 0) + (result.output_tokens or 0)
            self.ctx.costs.record(manifest, stage=stage, provider=result.provider, model=result.model, units=tokens,
                                  unit_type="image_tokens", usd=measured, request_id=result.request_id,
                                  estimated=False)
        self.ctx.cache.put_bytes(cache_kind, key, "png", result.image_bytes)
        return result.image_bytes, result, key, False

    def _record_asset(self, manifest: Manifest, asset_type: str, path: Path, prompt: BuiltPrompt, model: str,
                      provider: str, input_hash: str, cached: bool, request_id: str | None, **metadata: object) -> None:
        asset = Asset(type=asset_type, path=str(path), hash=sha256_file(path), provider=provider, model=model,
                      prompt_version=prompt.prompt_version, pipeline_version=self.ctx.settings.pipeline_version,
                      input_hash=input_hash, size_bytes=path.stat().st_size, request_id=request_id, cached=cached,
                      metadata={"prompt_hash": prompt.hash, **metadata})
        self.ctx.db.add_asset(manifest.story_id, asset.model_dump(mode="json"))

    # -- character reference sheets -----------------------------------------

    def ensure_character_references(self, manifest: Manifest, visual_bible: VisualBible, bible: CharacterBible,
                                     paths: StoryPaths, stage: str = "character_references") -> dict[str, ReferenceSheet]:
        cfg = self.ctx.settings.openai
        if not cfg.use_character_references:
            return {}
        sheets: dict[str, ReferenceSheet] = {}
        existing = {entry["name"]: entry for entry in manifest.character_references}
        builder = self.builder_for(manifest)
        for profile in bible.characters:
            prompt = builder.reference_prompt(profile, visual_bible)
            path = paths.images_dir / "references" / f"{slugify(profile.name)}.png"
            entry = existing.get(profile.name)
            if entry and entry.get("prompt_hash") == prompt.hash and file_is_valid(path, entry.get("file_hash")):
                sheets[profile.name] = ReferenceSheet(profile.name, path, entry["file_hash"])
                continue
            image_bytes, result, key, cached = self.request_image(prompt, size=cfg.reference_size, quality=cfg.reference_quality,
                                                          references=[], manifest=manifest, stage=stage,
                                                          cache_kind="reference")
            atomic_write_bytes(path, image_bytes)
            check = validate_image(path, min_stddev=self.ctx.settings.quality.image_min_stddev / 2)
            if not check.ok:
                self.ctx.cache.invalidate("reference", key, "png")
                raise ImageGenerationError(f"reference sheet for {profile.name} invalid: {check.errors}", {})
            file_hash = sha256_file(path)
            model = result.model if result else self.ctx.providers.image.model
            new_entry = {"name": profile.name, "path": str(path), "file_hash": file_hash, "prompt": prompt.text,
                         "prompt_hash": prompt.hash, "prompt_version": prompt.prompt_version, "model": model,
                         "size": cfg.reference_size, "quality": cfg.reference_quality, "cached": cached,
                         "created_at": utc_now_iso()}
            manifest.character_references = [e for e in manifest.character_references if e["name"] != profile.name]
            manifest.character_references.append(new_entry)
            self._record_asset(manifest, "character_reference", path, prompt, model,
                               self.ctx.providers.image.name, key, cached, result.request_id if result else None,
                               character=profile.name)
            sheets[profile.name] = ReferenceSheet(profile.name, path, file_hash)
        return sheets

    # -- scenes -------------------------------------------------------------

    def scene_prompt(self, scene: Scene, visual_bible: VisualBible, bible: CharacterBible,
                     references: dict[str, ReferenceSheet], manifest: Manifest | None = None
                     ) -> tuple[BuiltPrompt, list[ReferenceSheet]]:
        builder = self.builder_for(manifest) if manifest is not None else self.builder
        profiles: list[CharacterProfile] = builder.scene_characters(scene, bible)
        limit = self.ctx.settings.openai.max_reference_images_per_scene
        scene_refs = [references[p.name] for p in profiles if p.name in references][:limit]
        prompt = builder.scene_prompt(scene, visual_bible, bible, [r.name for r in scene_refs])
        return prompt, scene_refs

    def scene_is_current(self, manifest: Manifest, scene: Scene, prompt: BuiltPrompt,
                         references: list[ReferenceSheet]) -> bool:
        info = manifest.scene(scene.scene_number).image
        if info is None or not info.validated:
            return False
        expected = sha256_parts(prompt.hash, [r.file_hash for r in references])
        return info.prompt_hash == expected and file_is_valid(info.path, info.file_hash)

    def generate_scene(self, scene: Scene, visual_bible: VisualBible, *, manifest: Manifest, bible: CharacterBible,
                       paths: StoryPaths, references: dict[str, ReferenceSheet],
                       stage: str = "generate_images") -> SceneImageInfo:
        cfg = self.ctx.settings
        prompt, scene_refs = self.scene_prompt(scene, visual_bible, bible, references, manifest)
        if self.scene_is_current(manifest, scene, prompt, scene_refs):
            return manifest.scene(scene.scene_number).image  # type: ignore[return-value]

        image_bytes, result, key, cached = self.request_image(prompt, size=cfg.openai.image_size,
                                                      quality=cfg.openai.image_quality, references=scene_refs,
                                                      manifest=manifest, stage=stage)
        raw_path = paths.scene_image_raw(scene.scene_number)
        final_path = paths.scene_image(scene.scene_number)
        atomic_write_bytes(raw_path, image_bytes)
        atomic_write_bytes(final_path, fit_cover(image_bytes, cfg.video.width, cfg.video.height))
        check = validate_image(final_path, width=cfg.video.width, height=cfg.video.height,
                               min_stddev=cfg.quality.image_min_stddev)
        if not check.ok:
            self.ctx.cache.invalidate("image", key, "png")
            raise ImageGenerationError(f"scene {scene.scene_number} image invalid: {check.errors}",
                                       {scene.scene_number: "; ".join(check.errors)})
        model = result.model if result else (cfg.openai.edit_model if scene_refs else self.ctx.providers.image.model)
        info = SceneImageInfo(
            path=str(final_path), raw_path=str(raw_path), prompt=prompt.text,
            prompt_hash=sha256_parts(prompt.hash, [r.file_hash for r in scene_refs]),
            prompt_version=prompt.prompt_version, provider=self.ctx.providers.image.name, model=model,
            size=cfg.openai.image_size, quality=cfg.openai.image_quality, width=check.width, height=check.height,
            file_hash=sha256_file(final_path), request_id=result.request_id if result else None, cached=cached,
            validated=True, validation={**check.as_dict(), "reference_characters": [r.name for r in scene_refs]},
        )
        self._record_asset(manifest, "scene_image", final_path, prompt, model, info.provider, key, cached,
                           info.request_id, scene_number=scene.scene_number, size=info.size,
                           references=[r.name for r in scene_refs])
        # Keep a flat copy under output/images for browsing (section 4 layout).
        copy_if_different(final_path, cfg.path(cfg.paths.output) / "images" / manifest.story_id / final_path.name)
        return info

    def generate_all(self, manifest: Manifest, *, paths: StoryPaths, references: dict[str, ReferenceSheet],
                     on_scene_done: Callable[[int], None] | None = None, stage: str = "generate_images") -> None:
        script = manifest.story_script
        visual_bible = manifest.visual_bible
        if visual_bible is None:
            raise ImageGenerationError("visual bible missing", {})
        bible = manifest.character_bible_model
        failures: dict[int, str] = {}
        budget_error: BudgetExceeded | None = None
        workers = max(1, self.ctx.settings.concurrency.openai_image)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"img-{manifest.story_id}") as pool:
            futures = {pool.submit(self.generate_scene, scene, visual_bible, manifest=manifest, bible=bible,
                                   paths=paths, references=references, stage=stage): scene
                       for scene in script.scenes}
            for future in as_completed(futures):
                scene = futures[future]
                production = manifest.scene(scene.scene_number)
                try:
                    production.image = future.result()
                    production.error = None
                    log_event(logger, f"scene {scene.scene_number} image ready (cached={production.image.cached})",
                              story_id=manifest.story_id, stage=stage, scene_number=scene.scene_number,
                              model=production.image.model, path=production.image.path)
                except Exception as exc:  # noqa: BLE001 - collect per-scene failures, keep the rest
                    if isinstance(exc, BudgetExceeded):
                        budget_error = exc
                    failures[scene.scene_number] = str(exc)
                    production.error = str(exc)[:500]
                    log_event(logger, f"scene {scene.scene_number} image failed: {exc}", 40,
                              story_id=manifest.story_id, stage=stage, scene_number=scene.scene_number)
                if on_scene_done:
                    on_scene_done(scene.scene_number)
        if budget_error is not None:
            raise budget_error
        if failures:
            raise ImageGenerationError(f"{len(failures)} scene image(s) failed: {sorted(failures)}", failures)
