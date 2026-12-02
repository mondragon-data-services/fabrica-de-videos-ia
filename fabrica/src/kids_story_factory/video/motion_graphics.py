"""Motion-graphics plan for the HyperFrames render.

Documentaries: an LLM proposes on-screen graphics (chapter cards, scoreboards, stats, counters, lower thirds,
timelines) anchored to exact narration phrases; a deterministic validator keeps only graphics whose numbers are
in the producer's verified facts (or the narration) and whose anchor phrase really is in that scene. Kids stories
get no data graphics: their gentle title card, particles and good-night card come from the render profile.
"""

from __future__ import annotations

import json
import re
from typing import Any

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Manifest, MotionGraphicsInfo, StoryInput
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import profile_for
from kids_story_factory.story.structured import SchemaValidationError, StructuredTextService
from kids_story_factory.utils import sha256_parts, utc_now_iso
from kids_story_factory.video.diagrams import VARIANTS as DIAGRAM_VARIANTS

logger = get_logger(__name__)

PROMPT = "documentary_motion_graphics"
TEXT_FIELDS = ("num", "title", "sub", "home", "away", "meta", "big", "small", "suffix", "label")
REQUIRED = {
    "chapter": ("num", "title"),
    "score": ("home", "away"),
    "stat": ("big",),
    "counter": ("label",),
    "lower": ("title",),
    "timeline": (),
    "diagram": ("variant", "title"),
}
MAX_DIAGRAMS = 12
MAX_LEN = {"title": 40, "sub": 56, "meta": 56, "small": 56, "label": 56, "big": 14, "home": 16, "away": 16, "num": 3,
           "suffix": 10}
_NUMBER = re.compile(r"\d+(?:[.,]\d{3})*(?:[.,]\d+)?")


def numbers_in(text: str) -> set[str]:
    """Digit tokens with thousands separators removed ("1.455" -> "1455", "08" -> "8")."""
    out = set()
    for token in _NUMBER.findall(text or ""):
        compact = re.sub(r"[.,](?=\d{3}\b)", "", token)
        for part in re.split(r"[.,]", compact):
            out.add(str(int(part)) if part.isdigit() else part)
    return out


def overlay_numbers(ov: dict[str, Any]) -> set[str]:
    # a chapter's own number ("01") is a label, not a fact
    texts = [str(ov.get(f, "")) for f in TEXT_FIELDS if f != "num"]
    texts += [f"{i.get('label', '')} {i.get('sub', '')}" for i in ov.get("items") or []]
    found = numbers_in(" ".join(texts))
    if ov.get("type") == "score":
        found |= {str(int(ov.get("home_score", 0))), str(int(ov.get("away_score", 0)))}
    if ov.get("type") == "counter" or (ov.get("type") == "diagram" and ov.get("variant") == "gauge"):
        found.add(str(int(ov.get("value", 0))))
    if ov.get("type") == "diagram" and ov.get("variant") == "bars":
        found |= {str(int(float(i.get("value", 0) or 0))) for i in ov.get("items") or []}
    return found


def _diagram_problem(ov: dict[str, Any]) -> str:
    """Why a diagram cannot be drawn (empty when it can)."""
    variant, items = ov.get("variant"), ov.get("items") or []
    if variant not in DIAGRAM_VARIANTS:
        return f"unknown diagram variant {variant!r}"
    if variant == "gauge" and (int(ov.get("value", 0) or 0) <= 0 or not str(ov.get("label", "")).strip()):
        return "gauge needs a positive value and a label"
    if variant == "bars" and (not 2 <= len(items) <= 6 or any(float(i.get("value", 0) or 0) <= 0 for i in items)):
        return "bars need 2 to 6 items with positive values"
    if variant == "flow" and not 2 <= len(items) <= 5:
        return "flow needs 2 to 5 items"
    return ""


def validate_overlays(overlays: list[dict[str, Any]], narration: dict[int, str], allowed_numbers: set[str],
                      closing_scene: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(kept, dropped-with-reason). Deterministic guard against invented numbers and misplaced anchors."""
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []

    def drop(ov: dict[str, Any], reason: str) -> None:
        dropped.append({**ov, "reason": reason})

    chapters = 0
    for ov in overlays:
        scene, kind = int(ov.get("scene", 0)), ov.get("type")
        if scene not in narration:
            drop(ov, f"scene {scene} does not exist")
            continue
        if kind not in REQUIRED:
            drop(ov, f"unknown type {kind!r}")
            continue
        if scene == closing_scene:
            drop(ov, "no graphics in the closing scene")
            continue
        missing = [f for f in REQUIRED[kind] if not str(ov.get(f, "")).strip()]
        if kind == "timeline" and not 2 <= len(ov.get("items") or []) <= 8:
            missing.append("items")
        if missing:
            drop(ov, f"missing {missing}")
            continue
        too_long = [f for f, n in MAX_LEN.items() if len(str(ov.get(f, ""))) > n]
        if too_long:
            drop(ov, f"text too long in {too_long}")
            continue
        problem = _diagram_problem(ov) if kind == "diagram" else ""
        if problem:
            drop(ov, problem)
            continue
        if kind == "diagram" and sum(1 for k in kept if k["type"] == "diagram") >= MAX_DIAGRAMS:
            drop(ov, f"more than {MAX_DIAGRAMS} diagrams")
            continue
        phrase = str(ov.get("at_phrase", "")).strip()
        if kind == "chapter":
            if scene == 1:
                drop(ov, "no chapter card on the hook")
                continue
            chapters += 1
            ov = {**ov, "at_phrase": ""}
        elif not phrase or phrase.lower() not in narration[scene].lower():
            drop(ov, f"at_phrase not in scene {scene} narration: {phrase!r}")
            continue
        unverified = sorted(overlay_numbers(ov) - allowed_numbers)
        if unverified:
            drop(ov, f"numbers not in the verified facts: {unverified}")
            continue
        low, high = (5.0, 14.0) if kind == "diagram" else (2.5, 9.0)
        kept.append({**ov, "duration": max(low, min(high, float(ov.get("duration", 4.5))))})
    if chapters > 6:
        extra = [o for o in kept if o["type"] == "chapter"][6:]
        kept = [o for o in kept if o not in extra]
        dropped.extend({**o, "reason": "more than 6 chapter cards"} for o in extra)
    return kept, dropped


class MotionGraphicsPlanner:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self.structured = StructuredTextService(ctx)

    def plan(self, manifest: Manifest, story: StoryInput, *, stage: str = "motion_graphics") -> MotionGraphicsInfo:
        profile = profile_for(self.ctx.settings, story.content_type)
        hf_profile = self.ctx.settings.hyperframes.kids if profile.is_kids else self.ctx.settings.hyperframes.documentary
        script = manifest.story_script
        if not hf_profile.data_overlays or profile.is_kids:
            return MotionGraphicsInfo(generated_at=utc_now_iso())

        narration = {s.scene_number: s.narration for s in script.scenes}
        spec = self.ctx.prompts.get(PROMPT)
        input_hash = sha256_parts("motion-graphics-v1", spec.version, narration, story.key_facts, script.title,
                                  *([story.graphics_direction] if story.graphics_direction else []))
        current = manifest.motion_graphics
        if current.input_hash == input_hash and current.generated_at:
            return current

        scenes_text = "\n".join(
            f"{s.scene_number}. [{s.beat}] ~{round((manifest.scene(s.scene_number).audio.duration_seconds if manifest.scene(s.scene_number).audio else s.estimated_duration_seconds))}s: {s.narration}"
            for s in script.scenes)
        variables = {"title": script.title, "language": story.language, "key_facts": story.key_facts or "(none)",
                     "scenes": scenes_text, "max_overlays": max(6, len(script.scenes) * 3),
                     "graphics_direction": story.graphics_direction or "(none: use only the graphic types that fit)"}
        allowed = numbers_in(" ".join([story.key_facts or "", story.theme, script.title, story.youtube_title,
                                       story.youtube_description, *narration.values()]))
        try:
            output = self.structured.run(PROMPT, variables, manifest=manifest, stage=stage)
        except SchemaValidationError as exc:
            log_event(logger, f"motion graphics plan rejected, rendering without data graphics: {exc}", 30,
                      story_id=manifest.story_id, stage=stage)
            return MotionGraphicsInfo(input_hash=input_hash, generated_at=utc_now_iso())
        data = output.data
        kept, dropped = validate_overlays(list(data.get("overlays") or []), narration, allowed,
                                          closing_scene=script.scenes[-1].scene_number)
        all_text = " ".join(narration.values()).lower()
        keywords = [k for k in (data.get("keywords") or []) if k and k.lower() in all_text][:30]
        for d in dropped:
            log_event(logger, f"graphic dropped: {d['reason']}", 30, story_id=manifest.story_id, stage=stage)
        log_event(logger, f"{len(kept)} graphics planned ({len(dropped)} dropped), {len(keywords)} caption keywords",
                  story_id=manifest.story_id, stage=stage)
        return MotionGraphicsInfo(overlays=kept, keywords=keywords, dropped=dropped, input_hash=input_hash,
                                  provider=output.result.provider, model=output.result.model,
                                  prompt_version=output.prompt_version, generated_at=utc_now_iso())


def plan_as_json(info: MotionGraphicsInfo) -> str:
    return json.dumps({"keywords": info.keywords, "overlays": info.overlays}, ensure_ascii=False, indent=1)
