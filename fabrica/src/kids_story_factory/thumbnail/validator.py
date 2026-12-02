"""Thumbnail validation (section 24): 1280x720, YouTube size limit, contrast, not blank."""

from __future__ import annotations

from pathlib import Path

from kids_story_factory.visual.validator import ImageValidation, validate_image


def validate_thumbnail(path: Path, *, width: int, height: int, max_bytes: int, min_contrast: float) -> ImageValidation:
    result = validate_image(path, width=width, height=height, min_stddev=min_contrast, max_bytes=max_bytes)
    if result.errors:
        result.errors = [e.replace("looks blank/flat", "has low contrast") for e in result.errors]
    return result
