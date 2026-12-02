"""Visual Bible (section 11): global art direction from config/styles.yaml presets."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kids_story_factory.config import load_yaml
from kids_story_factory.models import VisualBible
from kids_story_factory.story.validator import find_forbidden_references

_STYLE_FIELDS = ("label", "art_direction", "palette", "lighting", "composition", "lens", "depth_of_field",
                 "proportions", "detail_level", "backgrounds", "expressions", "atmosphere", "negative")


@dataclass
class VisualBibleResult:
    bible: VisualBible
    warnings: list[str] = field(default_factory=list)


@dataclass
class StyleLibrary:
    version: str
    default_style: str
    styles: dict[str, dict[str, Any]]
    forbidden: list[str]
    continuity_rules: str

    @classmethod
    def load(cls, path: Path) -> StyleLibrary:
        raw = load_yaml(path)
        styles = raw.get("styles") or {}
        default = raw.get("default_style")
        if default not in styles:
            raise ValueError(f"{path}: default_style '{default}' is not defined")
        for key, style in styles.items():
            missing = [f for f in _STYLE_FIELDS if not style.get(f)]
            if missing:
                raise ValueError(f"{path}: style '{key}' is missing {missing}")
        library = cls(version=str(raw.get("version", "1.0.0")), default_style=default, styles=styles,
                      forbidden=[str(t) for t in raw.get("forbidden_style_references") or []],
                      continuity_rules=str(raw.get("continuity_rules", "")).strip())
        for key, style in styles.items():
            hits = find_forbidden_references(" ".join(str(style[f]) for f in _STYLE_FIELDS), library.forbidden)
            if hits:
                raise ValueError(f"{path}: style '{key}' contains forbidden references {hits}")
        return library

    def sanitize(self, text: str) -> tuple[str, list[str]]:
        """Remove brand/studio/artist references from free text art direction."""
        hits = find_forbidden_references(text, self.forbidden)
        cleaned = text
        for term in hits:
            cleaned = re.sub(re.escape(term), "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.;")
        return cleaned, hits

    def build(self, visual_style: str, default_style: str = "") -> VisualBibleResult:
        """A preset key uses that preset; free text is appended to the default preset as extra art direction.
        `default_style` is the content profile's own default (empty = this library's default_style)."""
        requested = (visual_style or "").strip()
        base = default_style if default_style in self.styles else self.default_style
        key = requested if requested in self.styles else base
        warnings: list[str] = []
        extra = ""
        if requested and requested not in self.styles:
            extra, hits = self.sanitize(requested)
            if hits:
                warnings.append(f"removed forbidden style references from visual_style: {hits}")
        style = self.styles[key]
        bible = VisualBible(style_key=key, extra_notes=extra, styles_version=self.version,
                            **{f: str(style[f]).strip() for f in _STYLE_FIELDS})
        return VisualBibleResult(bible=bible, warnings=warnings)
