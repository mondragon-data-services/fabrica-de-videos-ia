"""Image validation: decodable, expected size/aspect, not blank or flat."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps, ImageStat


@dataclass
class ImageValidation:
    ok: bool
    width: int = 0
    height: int = 0
    stddev: float = 0.0
    mean: float = 0.0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {"ok": self.ok, "width": self.width, "height": self.height, "stddev": round(self.stddev, 2),
                "mean": round(self.mean, 2), "errors": self.errors}


def validate_image(path: Path, *, width: int | None = None, height: int | None = None, min_stddev: float = 10.0,
                   max_bytes: int | None = None) -> ImageValidation:
    result = ImageValidation(ok=False)
    if not path.exists() or path.stat().st_size == 0:
        result.errors.append("file missing or empty")
        return result
    if max_bytes is not None and path.stat().st_size > max_bytes:
        result.errors.append(f"file is {path.stat().st_size} bytes (max {max_bytes})")
    data = path.read_bytes()
    try:
        with Image.open(io.BytesIO(data)) as probe_image:
            probe_image.verify()
        with Image.open(io.BytesIO(data)) as image:
            result.width, result.height = image.size
            gray = ImageOps.grayscale(image.convert("RGB"))
            stat = ImageStat.Stat(gray)
            result.stddev = float(stat.stddev[0])
            result.mean = float(stat.mean[0])
    except Exception as exc:  # noqa: BLE001 - any decode error means invalid
        result.errors.append(f"cannot decode image: {exc}")
        return result
    if width and height and (result.width, result.height) != (width, height):
        result.errors.append(f"size {result.width}x{result.height} != expected {width}x{height}")
    if result.stddev < min_stddev:
        result.errors.append(f"image looks blank/flat (stddev {result.stddev:.1f} < {min_stddev})")
    if result.mean < 8 or result.mean > 247:
        result.errors.append(f"image is almost entirely black or white (mean {result.mean:.1f})")
    result.ok = not result.errors
    return result


def fit_cover(image_bytes: bytes, width: int, height: int) -> bytes:
    """Scale + center-crop to exactly width x height (no letterboxing, no distortion)."""
    with Image.open(io.BytesIO(image_bytes)) as image:
        fitted = ImageOps.fit(image.convert("RGB"), (width, height), method=Image.Resampling.LANCZOS,
                              centering=(0.5, 0.5))
        buffer = io.BytesIO()
        fitted.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()
