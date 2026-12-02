"""Thumbnail (RF10): AI illustration with the story title painted as storybook lettering (proofread by a
vision check, overlay fallback), simple composition, high contrast, readable at small size."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Asset, CharacterBible, Manifest, StoryScript, ThumbnailInfo, VisualBible
from kids_story_factory.pipeline.budget import BudgetExceeded
from kids_story_factory.pipeline.checkpoints import StoryPaths, copy_if_different, file_is_valid
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import ContentProfile, profile_for
from kids_story_factory.thumbnail.validator import validate_thumbnail
from kids_story_factory.utils import atomic_write_bytes, sha256_file, sha256_parts, utc_now_iso
from kids_story_factory.story.structured import StructuredTextService
from kids_story_factory.visual.image_generator import ImageGenerator, ReferenceSheet
from kids_story_factory.visual.validator import fit_cover

logger = get_logger(__name__)

FALLBACK_FONTS = [
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


class ThumbnailError(RuntimeError):
    pass


def load_font(preferred: Path, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in [preferred, *map(Path, FALLBACK_FONTS)]:
        if candidate.exists():
            try:
                return ImageFont.truetype(str(candidate), size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def thumbnail_title(title: str, max_words: int, max_chars: int = 48) -> str:
    """Full story title for AI lettering; shortened only when too long to read on a thumbnail."""
    main = title.split("|")[0].strip()
    return main if len(main) <= max_chars else short_title(main, max_words)


def short_title(title: str, max_words: int) -> str:
    main = title.split("|")[0].split(":")[0].strip()
    words = main.split()
    return " ".join(words[:max_words]) + ("…" if len(words) > max_words else "")


def compose_thumbnail(image_bytes: bytes, *, width: int, height: int, title: str | None, font_file: Path,
                      text_side: str = "right") -> Image.Image:
    with Image.open(io.BytesIO(image_bytes)) as source:
        canvas = ImageOps.fit(source.convert("RGB"), (width, height), method=Image.Resampling.LANCZOS)
    if not title:
        return canvas
    # Gentle local darkening behind the title for contrast (no heavy boxes, no clickbait arrows).
    overlay = Image.new("L", (width, height), 0)
    region_x = int(width * 0.52) if text_side == "right" else 0
    ImageDraw.Draw(overlay).rectangle([region_x, 0, region_x + int(width * 0.48), height], fill=120)
    overlay = overlay.filter(ImageFilter.GaussianBlur(60))
    canvas = Image.composite(Image.new("RGB", (width, height), (10, 12, 30)), canvas, overlay)

    draw = ImageDraw.Draw(canvas)
    box_width = int(width * 0.42)
    lines = _wrap(title, draw, font_file, box_width)
    size = 120
    while size > 40:
        font = load_font(font_file, size)
        lines = _wrap(title, draw, font_file, box_width, size)
        heights = [draw.textbbox((0, 0), line, font=font, stroke_width=6)[3] for line in lines]
        widths = [draw.textbbox((0, 0), line, font=font, stroke_width=6)[2] for line in lines]
        if max(widths) <= box_width and sum(heights) * 1.15 <= height * 0.6 and len(lines) <= 3:
            break
        size -= 6
    font = load_font(font_file, size)
    total_height = sum(draw.textbbox((0, 0), line, font=font, stroke_width=6)[3] * 1.15 for line in lines)
    y = (height - total_height) / 2
    x_left = int(width * 0.55) if text_side == "right" else int(width * 0.04)
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font, stroke_width=6)
        x = x_left + (box_width - bbox[2]) / 2
        draw.text((x + 4, y + 5), line, font=font, fill=(0, 0, 0), stroke_width=6, stroke_fill=(0, 0, 0))
        draw.text((x, y), line, font=font, fill=(255, 244, 214), stroke_width=6, stroke_fill=(48, 30, 70))
        y += bbox[3] * 1.15
    return canvas


def _wrap(text: str, draw: ImageDraw.ImageDraw, font_file: Path, max_width: int, size: int = 120) -> list[str]:
    font = load_font(font_file, size)
    words, lines, current = text.split(), [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textbbox((0, 0), candidate, font=font, stroke_width=6)[2] <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def encode_under_limit(image: Image.Image, max_bytes: int) -> tuple[bytes, str]:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    if buffer.tell() <= max_bytes:
        return buffer.getvalue(), "png"
    for quality in (92, 88, 82, 75):
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality, optimize=True, progressive=True)
        if buffer.tell() <= max_bytes:
            return buffer.getvalue(), "jpg"
    raise ThumbnailError("cannot encode thumbnail under the size limit")


def _title_problems(review: dict[str, Any], profile: ContentProfile) -> list[str]:
    """What the thumbnail reviewer rejected, phrased as corrections for the next attempt."""
    problems = []
    if review.get("spelling_issues"):
        problems.append("misspelled: " + ", ".join(map(str, review["spelling_issues"])))
    if review.get("extra_text"):
        problems.append("remove every text except the title")
    if not review.get("readable_small"):
        problems.append("make the title larger and higher contrast")
    if review.get("misleading"):
        problems.append("keep the scene gentle and faithful to the story" if profile.is_kids
                        else "keep it honest and faithful to the documentary: no clickbait, no sensational "
                             "or frightening imagery")
    if review.get("characters_match") is not True:
        issues = ", ".join(map(str, review.get("character_issues") or [])) or "they differ from the sheets"
        problems.append(f"characters must match their model sheets exactly: {issues}")
    return problems


class ThumbnailGenerator:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self.images = ImageGenerator(ctx)

    def generate(self, manifest: Manifest, paths: StoryPaths, references: dict[str, ReferenceSheet],
                 stage: str = "generate_thumbnail", force: bool = False) -> ThumbnailInfo:
        cfg = self.ctx.settings
        tcfg = cfg.thumbnail
        script = manifest.story_script
        bible = manifest.character_bible_model
        visual_bible = manifest.visual_bible
        if visual_bible is None:
            raise ThumbnailError("visual bible missing")
        mode = tcfg.title_mode if tcfg.generate_with_ai else ("overlay" if tcfg.overlay_title else "none")
        title_text = thumbnail_title(script.title, tcfg.max_title_words)
        companions = self._main_companions(manifest)
        builder = self.images.builder_for(manifest)
        profile = profile_for(cfg, manifest.content_type)
        cast = builder.cast_for_thumbnail(script, bible, companions)
        refs = [references[p.name] for p in cast if p.name in references][:cfg.openai.max_reference_images_per_scene]
        input_hash = sha256_parts("thumb-v3", mode, title_text, bible.content_hash(), visual_bible.content_hash(),
                                  [p.name for p in cast], [r.file_hash for r in refs], tcfg.model_dump(),
                                  cfg.openai.thumbnail_size,
                                  cfg.openai.thumbnail_quality, profile.prompt_versions(self.ctx.prompts.versions()))
        current = manifest.thumbnail
        if not force and current.validated and current.prompt_hash == input_hash and file_is_valid(current.path):
            return current

        raw: bytes | None = None
        prompt_text, prompt_version, request_model, source = "", "", "", ""
        title_report: dict[str, object] = {"mode": mode}
        overlay_title: str | None = None

        if mode == "ai":
            titled = self._titled_ai(manifest, script, visual_bible, bible, title_text, companions, refs, stage)
            title_report.update(titled["report"])
            if titled["image"] is not None:
                raw, source = titled["image"], "ai_titled"
                prompt_text, prompt_version, request_model = titled["prompt"], titled["prompt_version"], titled["model"]
            elif tcfg.fallback_to_overlay:
                log_event(logger, "AI title text never matched; falling back to overlay title", 30,
                          story_id=manifest.story_id, stage=stage)
                mode = "overlay"
                title_report["fallback"] = "overlay"
            else:
                raise ThumbnailError(f"AI thumbnail title failed verification: {titled['report']}")

        if raw is None:
            prompt = builder.thumbnail_prompt(script, visual_bible, bible, companions=companions,
                                              reference_names=[r.name for r in refs])
            prompt_text, prompt_version = prompt.text, prompt.prompt_version
            source = "ai"
            if title_report.get("character_mismatch"):
                # The AI kept drawing the characters wrong: a validated scene illustration is faithful by design.
                raw, source = self._scene_fallback(manifest), "scene_image"
            elif tcfg.generate_with_ai:
                try:
                    raw, result, _key, _cached = self.images.request_image(
                        prompt, size=cfg.openai.thumbnail_size, quality=cfg.openai.thumbnail_quality,
                        references=refs, manifest=manifest, stage=stage, cache_kind="thumbnail")
                    request_model = result.model if result else self.ctx.providers.image.model
                except Exception as exc:  # noqa: BLE001 - fall back to an existing validated scene illustration
                    if isinstance(exc, BudgetExceeded):
                        raise
                    log_event(logger, f"AI thumbnail failed, using scene illustration: {exc}", 30,
                              story_id=manifest.story_id, stage=stage)
                    raw, source = self._scene_fallback(manifest), "scene_image"
            else:
                raw, source = self._scene_fallback(manifest), "scene_image"
            # the full title when it fits (wrapped over up to 3 lines); cutting it with "…" left covers like "…da…"
            overlay_title = thumbnail_title(script.title, tcfg.max_title_words) if mode == "overlay" else None

        atomic_write_bytes(paths.thumbnail_raw, raw)
        image = compose_thumbnail(raw, width=tcfg.width, height=tcfg.height, title=overlay_title,
                                  font_file=cfg.path(tcfg.font_file))
        data, extension = encode_under_limit(image, tcfg.max_file_bytes)
        output = paths.thumbnail if extension == "png" else paths.thumbnail.with_suffix(".jpg")
        stale = paths.thumbnail.with_suffix(".jpg") if extension == "png" else paths.thumbnail
        stale.unlink(missing_ok=True)
        atomic_write_bytes(output, data)
        check = validate_thumbnail(output, width=tcfg.width, height=tcfg.height, max_bytes=tcfg.max_file_bytes,
                                   min_contrast=tcfg.min_contrast_stddev)
        if not check.ok:
            raise ThumbnailError(f"thumbnail failed validation: {check.errors}")
        title_report["title"] = title_text if source == "ai_titled" else overlay_title
        info = ThumbnailInfo(path=str(output), raw_path=str(paths.thumbnail_raw), prompt=prompt_text,
                             prompt_hash=input_hash, provider=self.ctx.providers.image.name, model=request_model,
                             source=source, width=check.width, height=check.height, size_bytes=output.stat().st_size,
                             created_at=utc_now_iso(), validated=True,
                             validation={**check.as_dict(), "title_check": title_report})
        asset = Asset(type="thumbnail", path=str(output), hash=sha256_file(output), provider=info.provider,
                      model=request_model, prompt_version=prompt_version, pipeline_version=cfg.pipeline_version,
                      input_hash=input_hash, size_bytes=info.size_bytes or 0,
                      metadata={"source": source, "title_check": title_report})
        self.ctx.db.add_asset(manifest.story_id, asset.model_dump(mode="json"))
        copy_if_different(output, cfg.path(cfg.paths.output) / "thumbnails" / f"{manifest.story_id}{output.suffix}")
        return info

    def _main_companions(self, manifest: Manifest, limit: int = 1) -> list[str]:
        """Supporting characters that appear in the most scenes (shown next to the protagonist)."""
        script = manifest.story_script
        protagonist = script.protagonist.name if script.protagonist else ""
        counts: dict[str, int] = {}
        for scene in script.scenes:
            for name in scene.characters:
                if name != protagonist:
                    counts[name] = counts.get(name, 0) + 1
        return [n for n, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:limit]]

    def _titled_ai(self, manifest: Manifest, script: StoryScript, visual_bible: VisualBible, bible: CharacterBible,
                   title_text: str, companions: list[str], refs: list[ReferenceSheet], stage: str) -> dict[str, Any]:
        cfg = self.ctx.settings
        tcfg = cfg.thumbnail
        attempts: list[dict[str, Any]] = []
        feedback = ""
        sheets = "; ".join(f"image {i + 2} is the model sheet of {r.name}" for i, r in enumerate(refs))
        builder = self.images.builder_for(manifest)
        profile = profile_for(cfg, manifest.content_type)
        cast = builder.cast_for_thumbnail(script, bible, companions)
        check_cast = {"characters": "\n".join(f"- {p.to_prompt_text()}" for p in cast) or "- (none)",
                      "reference_note": f"{sheets}." if sheets else "No model sheets attached."}
        for attempt in range(1, max(1, tcfg.title_max_attempts) + 1):
            prompt = builder.titled_thumbnail_prompt(
                script, visual_bible, bible, title_text=title_text, language=manifest.language or "pt-BR",
                max_lines=tcfg.title_max_lines, feedback=feedback, companions=companions,
                reference_names=[r.name for r in refs])
            try:
                raw, result, key, cached = self.images.request_image(
                    prompt, size=cfg.openai.thumbnail_size, quality=cfg.openai.thumbnail_quality, references=refs,
                    manifest=manifest, stage=stage, cache_kind="thumbnail")
            except BudgetExceeded:
                raise
            except Exception as exc:  # noqa: BLE001 - provider failure: stop trying, caller falls back
                attempts.append({"attempt": attempt, "error": str(exc)[:300]})
                break
            model = result.model if result else self.ctx.providers.image.model
            if not tcfg.verify_title_text:
                attempts.append({"attempt": attempt, "verified": False})
                return {"image": raw, "prompt": prompt.text, "prompt_version": prompt.prompt_version, "model": model,
                        "report": {"attempts": attempts, "verified": False}}
            fitted = fit_cover(raw, tcfg.width, tcfg.height)
            review = StructuredTextService(self.ctx).run(
                profile.prompt("thumbnail_text_check"),
                {"title": title_text, "language": manifest.language or "pt-BR", **check_cast},
                manifest=manifest, stage="thumbnail_text_check",
                images=[fitted, *[r.path.read_bytes() for r in refs]]).data
            accepted = (review.get("matches_title") is True and not review.get("extra_text")
                        and review.get("readable_small") is True and not review.get("misleading")
                        and review.get("characters_match") is True)
            attempts.append({"attempt": attempt, "accepted": accepted, "cached": cached, **review})
            log_event(logger, f"thumbnail title check attempt {attempt}: accepted={accepted} "
                              f"read='{review.get('text_found')}'", story_id=manifest.story_id, stage=stage)
            if accepted:
                return {"image": raw, "prompt": prompt.text, "prompt_version": prompt.prompt_version, "model": model,
                        "report": {"attempts": attempts, "verified": True}}
            self.ctx.cache.invalidate("thumbnail", key, "png")
            problems = _title_problems(review, profile)
            feedback = (f"attempt {attempt} was rejected: the title was read as \"{review.get('text_found')}\"; "
                        f"{'; '.join(problems) or 'the title did not match'}. "
                        f"Write the title EXACTLY as \"{title_text}\".")
        character_mismatch = any(a.get("characters_match") is False for a in attempts)
        return {"image": None,
                "report": {"attempts": attempts, "verified": False, "character_mismatch": character_mismatch}}

    def _scene_fallback(self, manifest: Manifest) -> bytes:
        script = manifest.story_script
        beats = profile_for(self.ctx.settings, manifest.content_type).thumbnail_beats
        preferred = [s.scene_number for s in script.scenes if s.beat in beats]
        for number in [*preferred, *[s.scene_number for s in script.scenes]]:
            image = manifest.scene(number).image
            if image and file_is_valid(image.path):
                return Path(image.path).read_bytes()
        raise ThumbnailError("no validated scene image available for thumbnail fallback")
