"""Content safety (section 32): three layers — deterministic terms, provider moderation, LLM kids review.

Runs on the script (after generation) and again on the final image prompts (before image generation).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from kids_story_factory.config import load_yaml
from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import ContentType, Manifest, StoryInput, StoryScript
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.profiles import profile_for
from kids_story_factory.pipeline.retry import call_with_retry
from kids_story_factory.story.structured import StructuredTextService
from kids_story_factory.story.validator import find_forbidden_references
from kids_story_factory.utils import strip_accents

logger = get_logger(__name__)


class SafetyBlocked(RuntimeError):
    def __init__(self, message: str, report: SafetyReport) -> None:
        super().__init__(message)
        self.report = report


@dataclass
class SafetyFinding:
    layer: str  # terms | moderation | llm_review | style
    category: str
    severity: str  # block | review
    detail: str
    source: str = ""


@dataclass
class SafetyReport:
    target: str
    findings: list[SafetyFinding] = field(default_factory=list)
    layers: dict[str, Any] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return any(f.severity == "block" for f in self.findings)

    @property
    def score(self) -> float:
        if self.blocked:
            return 0.0
        return round(max(0.0, 1.0 - 0.05 * sum(1 for f in self.findings if f.severity == "review")), 3)

    def as_dict(self) -> dict[str, Any]:
        return {"target": self.target, "blocked": self.blocked, "score": self.score, "layers": self.layers,
                "findings": [f.__dict__ for f in self.findings]}

    def summary(self) -> str:
        blocking = [f"{f.layer}:{f.category}({f.detail})" for f in self.findings if f.severity == "block"]
        return "; ".join(blocking[:8]) or "no blocking findings"


@dataclass
class SafetyTerms:
    categories: dict[str, dict[str, list[str]]]

    @classmethod
    def load(cls, path: Path) -> SafetyTerms:
        raw = load_yaml(path)
        return cls(categories={name: {level: [str(t) for t in terms or []] for level, terms in levels.items()}
                               for name, levels in (raw.get("categories") or {}).items()})

    def scan(self, text: str, source: str) -> list[SafetyFinding]:
        normalized = strip_accents(text).lower()
        findings = []
        for category, levels in self.categories.items():
            for level, terms in levels.items():
                for term in terms:
                    pattern = rf"(?<!\w){re.escape(strip_accents(term).lower())}(?!\w)"
                    match = re.search(pattern, normalized)
                    if match:
                        start = max(0, match.start() - 40)
                        findings.append(SafetyFinding(layer="terms", category=category,
                                                      severity="block" if level == "block" else "review",
                                                      detail=f"'{term}' in …{normalized[start:match.end() + 40]}…",
                                                      source=source))
        return findings


class SafetyChecker:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self._terms_by_file: dict[str, SafetyTerms] = {}

    @cached_property
    def terms(self) -> SafetyTerms:
        """The kids terms (quality.safety_terms_file)."""
        return self.terms_for(ContentType.KIDS)

    def terms_for(self, content_type: ContentType | str) -> SafetyTerms:
        """Each content type scans with its own list: science vocabulary is fine in a documentary."""
        path = profile_for(self.ctx.settings, content_type).safety_terms_file
        if path not in self._terms_by_file:
            self._terms_by_file[path] = SafetyTerms.load(self.ctx.settings.path(path))
        return self._terms_by_file[path]

    def _moderate(self, report: SafetyReport, texts: list[str], manifest: Manifest, stage: str) -> None:
        provider = self.ctx.providers.moderation
        if provider.name == "none":
            report.layers["moderation"] = "disabled"
            return
        chunks = [t for t in texts if t.strip()]
        flagged_any = False
        categories: dict[str, bool] = {}
        for start in range(0, len(chunks), 20):
            batch = chunks[start:start + 20]
            result = call_with_retry(lambda b=batch: provider.moderate(b), self.ctx.retry_policy, logger=logger,
                                     operation="moderation", story_id=manifest.story_id, stage=stage)
            flagged_any = flagged_any or result.flagged
            categories.update({k: True for k, v in result.categories.items() if v})
        report.layers["moderation"] = {"provider": provider.name, "flagged": flagged_any, "categories": categories}
        if flagged_any:
            blocks = profile_for(self.ctx.settings, manifest.content_type).moderation_blocks(set(categories))
            report.findings.append(SafetyFinding(layer="moderation", category=",".join(sorted(categories)) or "flagged",
                                                 severity="block" if blocks else "review",
                                                 detail="provider moderation flagged content" if blocks
                                                 else "provider moderation flagged non-graphic violence (allowed "
                                                      "in documentaries, lowers the score)"))

    def _llm_review(self, report: SafetyReport, content: str, content_type: str, story: StoryInput,
                    manifest: Manifest, stage: str) -> None:
        if not self.ctx.settings.quality.llm_safety_review:
            report.layers["llm_review"] = "disabled"
            return
        profile = profile_for(self.ctx.settings, story.content_type)
        variables: dict[str, Any] = {"content_type": content_type, "age_min": story.age_min, "age_max": story.age_max,
                                     "content": content}
        if not profile.is_kids:
            variables["audience"] = story.audience or f"general audience, ages {story.age_min}+"
        output = StructuredTextService(self.ctx).run(profile.prompt("safety_review"), variables, manifest=manifest,
                                                     stage=stage)
        data = output.data
        report.layers["llm_review"] = {"safe": data.get("safe"), "score": data.get("score"),
                                       "issues": len(data.get("issues", []))}
        for issue in data.get("issues", []):
            severity = "block" if issue.get("severity") == "high" else "review"
            report.findings.append(SafetyFinding(layer="llm_review", category=str(issue.get("category")),
                                                 severity=severity, detail=str(issue.get("explanation"))[:300],
                                                 source=str(issue.get("excerpt"))[:200]))
        if data.get("safe") is False and not any(f.severity == "block" for f in report.findings):
            # Kids: an unsafe verdict blocks on its own. Documentary: only a "high" issue blocks — the model sets
            # "safe" inconsistently (DOC001 got safe=true, then safe=false for the same medium fact-check note),
            # and a producer-requested line would then block every regeneration. The editor sees the notes.
            report.findings.append(SafetyFinding(layer="llm_review", category="unsafe",
                                                 severity="block" if profile.is_kids else "review",
                                                 detail="reviewer marked content unsafe"))

    def check_script(self, script: StoryScript, story: StoryInput, manifest: Manifest,
                     stage: str = "content_safety") -> SafetyReport:
        report = SafetyReport(target="script")
        terms = self.terms_for(story.content_type)
        fields = {"title": script.title, "logline": script.logline, "moral": script.moral}
        fields.update({f"scene_{s.scene_number}": s.narration for s in script.scenes})
        for source, text in fields.items():
            report.findings.extend(terms.scan(text, source))
        report.layers["terms"] = {"checked_fields": len(fields)}
        self._moderate(report, list(fields.values()), manifest, stage)
        self._llm_review(report, json.dumps({"title": script.title, "moral": script.moral,
                                             "narration": [s.narration for s in script.scenes]}, ensure_ascii=False),
                         profile_for(self.ctx.settings, story.content_type).narration_label, story, manifest, stage)
        log_event(logger, f"script safety: blocked={report.blocked} score={report.score}", story_id=manifest.story_id,
                  stage=stage, details=report.summary())
        return report

    def check_image_prompts(self, prompts: dict[str, str], story: StoryInput, manifest: Manifest,
                            stage: str = "image_prompt_safety", scan_texts: dict[str, str] | None = None
                            ) -> SafetyReport:
        """Second textual validation, right before any image is generated.

        Term scanning uses `scan_texts` (the story-specific parts) because the shared visual bible contains
        negative instructions such as "no gore" that would otherwise match; moderation and style checks
        run on the full final prompts.
        """
        report = SafetyReport(target="image_prompts")
        terms = self.terms_for(story.content_type)
        for source, text in (scan_texts or prompts).items():
            report.findings.extend(terms.scan(text, source))
        for source, text in prompts.items():
            for hit in find_forbidden_references(text, self.ctx.styles.forbidden):
                report.findings.append(SafetyFinding(layer="style", category="forbidden_style_reference",
                                                     severity="block", detail=hit, source=source))
        report.layers["terms"] = {"checked_prompts": len(prompts)}
        self._moderate(report, list(prompts.values()), manifest, stage)
        log_event(logger, f"image prompt safety: blocked={report.blocked}", story_id=manifest.story_id, stage=stage,
                  details=report.summary())
        return report
