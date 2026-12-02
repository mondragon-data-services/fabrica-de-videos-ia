"""Per-lesson configuration (edit/lesson.json) and the fixed paths of the toolkit.

Everything that changes from one lesson to the next lives in lesson.json; everything that makes a video look and
sound like your brand (brand/marca.json, logo, fonts, templates, face bubble, audio identity) lives in the
toolkit and is the same for every lesson. See STYLE.md.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOOLKIT = Path(__file__).resolve().parent.parent
BRAND = TOOLKIT / "brand"
TEMPLATES = TOOLKIT / "graphics"
FPS = 30
W, H = 1920, 1080
HYPERFRAMES = "hyperframes@0.8.94"

# cutting defaults (overridable per lesson in "tuning")
DEFAULT_TUNING = {
    "join_gap": 0.55,          # words closer than this belong to the same run
    "pad_in": 0.10,            # kept before the first word of a run
    "pad_out": 0.16,           # kept after the last word of a run
    "timelapse_min_gap": 3.0,  # silent screen action longer than this becomes a timelapse (screen layouts only)
    "timelapse_ratio": 8.0,    # output length = gap / ratio ...
    "timelapse_min": 1.4,      # ... clamped to [min, max] seconds
    "timelapse_max": 4.0,
    "filler_regex": r"^(é+|e+|ã+|hã+|hum+|ah+|ó|tá|né|então|bom)$",
    "drop_events": ["[tosse]", "[pigarro]"],
}


@dataclass
class Lesson:
    edit_dir: Path
    data: dict[str, Any]
    tuning: dict[str, Any] = field(default_factory=dict)

    # ---- paths ------------------------------------------------------------------------------------------------
    @property
    def folder(self) -> Path:
        return self.edit_dir.parent

    @property
    def source(self) -> Path:
        return self.folder / self.data["source"]

    @property
    def transcript(self) -> Path:
        return self.edit_dir / self.data.get("transcript", f"transcripts/{self.source.stem}.json")

    @property
    def deck_dir(self) -> Path:
        return self.edit_dir / self.data.get("deck_dir", "deck")

    @property
    def parts(self) -> Path:
        return self.edit_dir / "parts"

    @property
    def renders(self) -> Path:
        return self.edit_dir / "graphics"

    @property
    def publish(self) -> Path:
        return self.edit_dir / "publicar"

    # ---- content ----------------------------------------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    @property
    def sections(self) -> list[tuple[float, float, str]]:
        return [(float(a), float(b), str(lay)) for a, b, lay in self.data["sections"]]

    @property
    def layouts(self) -> dict[str, dict[str, Any]]:
        return self.data["layouts"]

    @property
    def screen_layouts(self) -> set[str]:
        """Layouts that show the recorded screen (timelapses only happen there)."""
        return {name for name, lay in self.layouts.items() if not lay.get("slides")}

    @property
    def drops(self) -> list[tuple[float, float]]:
        return [(float(d[0]), float(d[1])) for d in self.data.get("drop", [])]


def load(edit_dir: Path | str) -> Lesson:
    edit_dir = Path(edit_dir).resolve()
    if edit_dir.name != "edit" and (edit_dir / "edit").is_dir():
        edit_dir = edit_dir / "edit"
    data = json.loads((edit_dir / "lesson.json").read_text(encoding="utf-8"))
    return Lesson(edit_dir=edit_dir, data=data, tuning={**DEFAULT_TUNING, **data.get("tuning", {})})
