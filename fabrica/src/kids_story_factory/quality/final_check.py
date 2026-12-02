"""Quality Gate (sections 31 and 55). Any critical failure blocks publication.

CONTENT SAFETY -> SCRIPT -> AUDIO -> IMAGES -> VISUAL CONSISTENCY -> VIDEO -> METADATA -> THUMBNAIL
-> ORIGINALITY -> BUDGET -> FINAL QUALITY GATE
"""

from __future__ import annotations

from pathlib import Path

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Manifest, QualityCheck, QualityInfo, StoryInput
from kids_story_factory.pipeline.checkpoints import file_is_valid
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.quality.consistency import check_visual_consistency
from kids_story_factory.quality.originality import OriginalityChecker
from kids_story_factory.quality.safety import SafetyChecker
from kids_story_factory.quality.transcript import check_narration_transcripts
from kids_story_factory.story.planner import plan_story
from kids_story_factory.story.validator import validate_script
from kids_story_factory.thumbnail.validator import validate_thumbnail
from kids_story_factory.utils import utc_now_iso
from kids_story_factory.video.validator import validate_video
from kids_story_factory.visual.validator import validate_image
from kids_story_factory.youtube.metadata import build_metadata, validate_metadata

logger = get_logger(__name__)


def _result(check_type: str, errors: list[str], details: dict | None = None, warnings: list[str] | None = None,
            critical: bool = True) -> QualityCheck:
    status = "FAIL" if errors else ("WARN" if warnings else "PASS")
    score = 0.0 if errors else max(0.0, 1.0 - 0.05 * len(warnings or []))
    return QualityCheck(check_type=check_type, status=status, score=round(score, 3), critical=critical,
                        details={"errors": errors, "warnings": warnings or [], **(details or {})})


class QualityGate:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx

    def content_safety(self, manifest: Manifest, story: StoryInput) -> QualityCheck:
        report = SafetyChecker(self.ctx).check_script(manifest.story_script, story, manifest, stage="quality_safety")
        return QualityCheck(check_type="content_safety", status="FAIL" if report.blocked else
                            ("WARN" if report.findings else "PASS"), score=report.score, critical=True,
                            details=report.as_dict())

    def script_validation(self, manifest: Manifest, story: StoryInput) -> QualityCheck:
        script = manifest.story_script
        narration_seconds = manifest.audio.narration_duration_seconds or 0
        wpm = script.word_count / (narration_seconds / 60) if narration_seconds else None
        report = validate_script(script, story, plan_story(story, self.ctx.settings, words_per_minute=wpm),
                                 self.ctx.settings, self.ctx.styles.forbidden)
        return _result("script_validation", report.errors, report.as_dict(), report.warnings)

    def audio_validation(self, manifest: Manifest) -> QualityCheck:
        errors, warnings = [], []
        for scene in manifest.story_script.scenes:
            audio = manifest.scene(scene.scene_number).audio
            if audio is None or not audio.validated or not file_is_valid(audio.path, audio.file_hash):
                errors.append(f"scene {scene.scene_number}: narration missing or changed")
            elif audio.validation.get("warnings"):
                warnings.extend(f"scene {scene.scene_number}: {w}" for w in audio.validation["warnings"])
        if not manifest.audio.validated or not file_is_valid(manifest.audio.mix_path):
            errors.append("final mix missing or not validated")
        duration = manifest.audio.duration_check
        if not duration.get("in_range"):
            errors.append(f"DURATION_OUT_OF_RANGE: {duration.get('measured_seconds')}s not in "
                          f"{duration.get('min_seconds')}-{duration.get('max_seconds')}s")
        if manifest.audio.music is None:
            warnings.append("no background music (narration-only mix)")
        return _result("audio_validation", errors, {"duration": duration}, warnings)

    def image_validation(self, manifest: Manifest) -> QualityCheck:
        cfg = self.ctx.settings
        errors = []
        for scene in manifest.story_script.scenes:
            image = manifest.scene(scene.scene_number).image
            if image is None:
                errors.append(f"scene {scene.scene_number}: no image")
                continue
            check = validate_image(Path(image.path), width=cfg.video.width, height=cfg.video.height,
                                   min_stddev=cfg.quality.image_min_stddev)
            if not check.ok:
                errors.append(f"scene {scene.scene_number}: {check.errors}")
        return _result("image_validation", errors, {"scenes": len(manifest.story_script.scenes)})

    def video_validation(self, manifest: Manifest) -> QualityCheck:
        cfg = self.ctx.settings.video
        video = manifest.video
        if not video.validated or not file_is_valid(video.path, video.file_hash):
            return _result("video_validation", ["final video missing, not validated or modified after render"])
        check = validate_video(self.ctx.providers.ffmpeg, Path(video.path), width=cfg.width, height=cfg.height,
                               fps=cfg.fps, expected_duration=video.duration_seconds, duration_tolerance=0.05,
                               full_decode=False)
        return _result("video_validation", check.errors, check.as_dict(), check.warnings)

    def metadata_validation(self, manifest: Manifest, story: StoryInput) -> QualityCheck:
        try:
            meta = build_metadata(manifest, story, self.ctx.settings, self.ctx.prompts)
        except ValueError as exc:
            return _result("metadata_validation", [str(exc)])
        return _result("metadata_validation", validate_metadata(meta), {"metadata": meta.as_dict()}, meta.notes)

    def thumbnail_validation(self, manifest: Manifest) -> QualityCheck:
        cfg = self.ctx.settings.thumbnail
        if not manifest.thumbnail.path:
            return _result("thumbnail_validation", ["thumbnail missing"])
        check = validate_thumbnail(Path(manifest.thumbnail.path), width=cfg.width, height=cfg.height,
                                   max_bytes=cfg.max_file_bytes, min_contrast=cfg.min_contrast_stddev)
        return _result("thumbnail_validation", check.errors, check.as_dict())

    def budget(self, manifest: Manifest) -> QualityCheck:
        limit = self.ctx.settings.budget.max_story_cost_usd
        errors = [f"BUDGET_EXCEEDED: ${manifest.cost.total_usd:.4f} > ${limit:.2f}"] if manifest.cost.total_usd > limit else []
        return _result("budget", errors, {"total_usd": manifest.cost.total_usd, "limit_usd": limit})

    def run(self, manifest: Manifest, story: StoryInput) -> QualityInfo:
        checks = [
            self.content_safety(manifest, story),
            self.script_validation(manifest, story),
            self.audio_validation(manifest),
            check_narration_transcripts(self.ctx, manifest, story),
            self.image_validation(manifest),
            check_visual_consistency(manifest, references_enabled=self.ctx.settings.openai.use_character_references),
            self.video_validation(manifest),
            self.metadata_validation(manifest, story),
            self.thumbnail_validation(manifest),
            OriginalityChecker(self.ctx.db, self.ctx.settings.quality.originality_max_similarity).check(
                manifest.story_id, manifest.story_script, manifest.content_type.value),
            self.budget(manifest),
        ]
        score = round(sum(c.score for c in checks) / len(checks), 4)
        blocked = [f"{c.check_type}: {'; '.join(map(str, c.details.get('errors', [])))[:300] or c.status}"
                   for c in checks if c.critical and c.status == "FAIL"]
        min_score = self.ctx.settings.quality.min_score
        if not blocked and score < min_score:
            blocked.append(f"quality score {score} < threshold {min_score}")
        for check in checks:
            self.ctx.db.add_quality_check(manifest.story_id, check.check_type, check.status, check.score, check.details)
        final = QualityCheck(check_type="final_quality_gate", status="FAIL" if blocked else "PASS", score=score,
                             critical=True, details={"blocked_reasons": blocked, "min_score": min_score})
        self.ctx.db.add_quality_check(manifest.story_id, final.check_type, final.status, final.score, final.details)
        log_event(logger, f"quality gate {'PASSED' if not blocked else 'BLOCKED'} (score {score})",
                  story_id=manifest.story_id, stage="run_quality_checks", details=blocked or None)
        return QualityInfo(checks=[*checks, final], score=score, passed=not blocked, blocked_reasons=blocked,
                           checked_at=utc_now_iso())
