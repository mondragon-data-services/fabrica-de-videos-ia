"""PipelineOrchestrator (section 45): sequences stages, persists checkpoints, maps failures to states.

It contains no provider-specific logic: every stage delegates to a domain service.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Any

from kids_story_factory.audio.mixer import AudioMixer, LicensedAsset, MixError
from kids_story_factory.audio.music import MusicComposer, MusicGenerationError
from kids_story_factory.audio.tts import NarrationError, VoiceGenerator
from kids_story_factory.config import ApprovalMode, Mode
from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import ContentType, ErrorCode, Manifest, StageEvent, StoryInput, StoryStatus
from kids_story_factory.pipeline import stages
from kids_story_factory.pipeline.budget import BudgetExceeded
from kids_story_factory.pipeline.checkpoints import StoryPaths
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import ProviderError
from kids_story_factory.profiles import profile_for
from kids_story_factory.quality.final_check import QualityGate
from kids_story_factory.quality.originality import OriginalityChecker
from kids_story_factory.quality.safety import SafetyBlocked, SafetyChecker
from kids_story_factory.spreadsheet.workbook import source_for
from kids_story_factory.story.generator import ScriptGenerationError, StoryGenerator
from kids_story_factory.story.planner import plan_story
from kids_story_factory.story.validator import validate_script
from kids_story_factory.thumbnail.generator import ThumbnailError, ThumbnailGenerator
from kids_story_factory.utils import atomic_write_json, sha256_parts, utc_now_iso
from kids_story_factory.video.ffmpeg import FFmpegError
from kids_story_factory.video.hyperframes import HyperFramesError, HyperFramesRenderer
from kids_story_factory.video.motion_graphics import MotionGraphicsPlanner
from kids_story_factory.video.renderer import RenderError, VideoRenderer
from kids_story_factory.video.scene_builder import build_timeline
from kids_story_factory.visual.character_bible import CharacterBibleBuilder, CharacterBibleError
from kids_story_factory.visual.image_generator import ImageGenerationError, ImageGenerator
from kids_story_factory.youtube.status import ProcessingFailed, ProcessingMonitor, ProcessingTimeout
from kids_story_factory.youtube.uploader import UploadBlocked, UploadUncertain, YouTubeUploader, approval_mode

logger = get_logger(__name__)
S = StoryStatus


class Outcome(Enum):
    CONTINUE = "continue"
    STOP = "stop"          # graceful pause (awaiting approval, upload disabled, `until` reached)
    RESTART = "restart"    # an earlier checkpoint was rewound (e.g. duration adjustment)


class BlockedError(RuntimeError):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class PipelineOrchestrator:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx
        self._sheet_lock = threading.Lock()
        self._manifest_lock = threading.RLock()

    # ------------------------------------------------------------------ public API

    def run_story(self, story: StoryInput, *, until: StoryStatus | None = None, upload: bool | None = None,
                  force_reupload: bool = False) -> Manifest:
        with self.ctx.store.lock_for(story.story_id):
            manifest = self._load_or_create(story)
            paths = self.ctx.store.paths(story.story_id).create()
            if manifest.status in stages.ERROR_STATES:
                checkpoint = stages.resume_point(manifest)
                log_event(logger, f"resuming from checkpoint {checkpoint} after {manifest.status} "
                                  f"({manifest.error_code})", story_id=story.story_id, stage="resume")
                manifest.retry_count += 1
                stages.transition(manifest, checkpoint)
            manifest.started_at = manifest.started_at or utc_now_iso()
            self._save(manifest)

            steps = self._steps(upload, force_reupload)
            restarts = 0
            while True:
                outcome = Outcome.CONTINUE
                for target, stage_name, fn in steps:
                    if stages.reached(manifest.status, target):
                        continue
                    if until is not None and stages.reached(manifest.status, until):
                        outcome = Outcome.STOP
                        break
                    outcome = self._run_stage(manifest, story, paths, stage_name, fn)
                    if outcome is not Outcome.CONTINUE:
                        break
                if outcome is Outcome.RESTART and restarts < 10:
                    restarts += 1
                    continue
                break
            self._finalize(manifest)
            return manifest

    def approve(self, story_id: str, *, by: str, notes: str = "", script: bool = False) -> Manifest:
        manifest = self._require(story_id)
        if script:
            manifest.script.approved, manifest.script.approved_by = True, by
            manifest.script.approved_at = utc_now_iso()
        else:
            if manifest.quality.passed is not True:
                raise BlockedError(ErrorCode.QUALITY_GATE_FAILED, "cannot approve: quality gate has not passed")
            manifest.approval.approved, manifest.approval.approved_by = True, by
            manifest.approval.approved_at, manifest.approval.notes = utc_now_iso(), notes
        self._save(manifest)
        log_event(logger, f"{'script' if script else 'publication'} approved by {by}", story_id=story_id, stage="approve")
        return manifest

    def link_existing_upload(self, story_id: str, video_id: str, *, by: str) -> Manifest:
        """Register a video uploaded outside the pipeline (e.g. manually in YouTube Studio) so it is never re-uploaded."""
        manifest = self._require(story_id)
        if manifest.youtube.video_id and manifest.youtube.video_id != video_id:
            raise BlockedError(ErrorCode.UPLOAD_UNCERTAIN,
                               f"story {story_id} is already linked to {manifest.youtube.video_id}")
        if manifest.quality.passed is not True:
            raise BlockedError(ErrorCode.QUALITY_GATE_FAILED, "cannot link: the story has not passed the quality gate")
        status = self.ctx.providers.youtube.get_processing_status(video_id)
        if status.processing_status == "not_found":
            raise ProviderError(f"video {video_id} not found on the authorized channel", provider="youtube",
                                retryable=False)
        now = utc_now_iso()
        if not manifest.approval.approved:
            manifest.approval.approved, manifest.approval.approved_by = True, by
            manifest.approval.approved_at, manifest.approval.notes = now, "approved by manual YouTube upload"
        youtube = manifest.youtube
        youtube.video_id, youtube.url = video_id, f"https://www.youtube.com/watch?v={video_id}"
        youtube.upload_state = "PROCESSED" if status.processing_status == "succeeded" else "UPLOADED"
        youtube.privacy_status, youtube.upload_status = status.privacy_status, status.upload_status
        youtube.processing_status, youtube.uploaded_at, youtube.last_checked_at = status.processing_status, now, now
        youtube.metadata = {**youtube.metadata, "linked_manually_by": by, "title": status.raw.get("snippet", {}).get("title")}
        target = S.PUBLISHED if status.processing_status == "succeeded" else S.YOUTUBE_PROCESSING
        for step in stages.HAPPY_PATH[stages.index_of(manifest.status) + 1: stages.index_of(target) + 1]:
            stages.transition(manifest, step)
        manifest.history.append(StageEvent(stage="link_youtube", status="SUCCESS", started_at=now, finished_at=now,
                                           duration_ms=0))
        self.ctx.db.upsert_upload(story_id, marker="manual", video_id=video_id, url=youtube.url,
                                  state=youtube.upload_state, privacy_status=status.privacy_status,
                                  upload_status=status.upload_status, processing_status=status.processing_status)
        manifest.completed_at = manifest.completed_at or now
        self._save(manifest)
        self.sync_sheet([manifest])
        log_event(logger, f"linked existing YouTube video {video_id}", story_id=story_id, stage="link_youtube",
                  youtube_video_id=video_id)
        return manifest

    def set_youtube_privacy(self, story_id: str, privacy_status: str, *, by: str) -> Manifest:
        """Change the visibility of a story's YouTube video. Public requires a passed quality gate and approval."""
        if privacy_status not in {"private", "unlisted", "public"}:
            raise BlockedError(ErrorCode.VALIDATION_ERROR, f"invalid privacy {privacy_status!r}")
        manifest = self._require(story_id)
        if not manifest.youtube.video_id:
            raise BlockedError(ErrorCode.VALIDATION_ERROR, f"story {story_id} has no YouTube video")
        if privacy_status != "private" and (manifest.quality.passed is not True or not manifest.approval.approved):
            raise BlockedError(ErrorCode.QUALITY_GATE_FAILED,
                               "only stories that passed the quality gate and were approved can be made visible")
        new_privacy = self.ctx.providers.youtube.set_privacy(manifest.youtube.video_id, privacy_status)
        manifest.youtube.privacy_status = new_privacy
        manifest.youtube.metadata = {**manifest.youtube.metadata, "privacy_changed_by": by,
                                     "privacy_changed_at": utc_now_iso()}
        manifest.history.append(StageEvent(stage="set_youtube_privacy", status=new_privacy.upper(),
                                           started_at=utc_now_iso(), finished_at=utc_now_iso()))
        self.ctx.db.upsert_upload(story_id, privacy_status=new_privacy)
        self._save(manifest)
        self.sync_sheet([manifest])
        log_event(logger, f"YouTube privacy set to {new_privacy} by {by}", story_id=story_id,
                  stage="set_youtube_privacy", youtube_video_id=manifest.youtube.video_id)
        return manifest

    def regenerate_thumbnail(self, story_id: str, *, force: bool = True, set_on_youtube: bool = False) -> Manifest:
        """Rebuild only the thumbnail (status unchanged, works for published stories). Optionally push it to YouTube."""
        manifest = self._require(story_id)
        if manifest.visual_bible is None or manifest.script.data is None:
            raise BlockedError(ErrorCode.VALIDATION_ERROR, "story has no script/visual bible yet")
        paths = self.ctx.store.paths(story_id).create()
        references = ImageGenerator(self.ctx).ensure_character_references(
            manifest, manifest.visual_bible, manifest.character_bible_model, paths)
        manifest.thumbnail = ThumbnailGenerator(self.ctx).generate(manifest, paths, references, force=force)
        manifest.history.append(StageEvent(stage="regenerate_thumbnail", status="SUCCESS", started_at=utc_now_iso(),
                                           finished_at=utc_now_iso()))
        if set_on_youtube:
            if not manifest.youtube.video_id:
                raise BlockedError(ErrorCode.VALIDATION_ERROR, "story has no YouTube video to update")
            self.ctx.providers.youtube.set_thumbnail(manifest.youtube.video_id, Path(manifest.thumbnail.path or ""))
            manifest.youtube.thumbnail_set = True
            log_event(logger, "thumbnail updated on YouTube", story_id=story_id, stage="regenerate_thumbnail",
                      youtube_video_id=manifest.youtube.video_id)
        self._save(manifest)
        self.sync_sheet([manifest])
        return manifest

    def rewind(self, story_id: str, checkpoint: StoryStatus) -> Manifest:
        """Go back to an earlier checkpoint (never past an upload). Approval and quality must be earned again."""
        manifest = self._require(story_id)
        stages.rewind_to(manifest, checkpoint)
        manifest.quality.passed = None
        manifest.approval.approved = False
        self._save(manifest)
        return manifest

    def rewind_for_render(self, story_id: str, *, force: bool = False) -> Manifest:
        manifest = self._require(story_id)
        stages.rewind_to(manifest, S.IMAGES_GENERATED)
        if force:
            manifest.video.validated = False
            manifest.audio.validated = False
        manifest.quality.passed = None
        manifest.approval.approved = False
        self._save(manifest)
        return manifest

    def rewind_for_quality(self, story_id: str) -> Manifest:
        manifest = self._require(story_id)
        stages.rewind_to(manifest, S.THUMBNAIL_GENERATED)
        manifest.quality.passed = None
        self._save(manifest)
        return manifest

    # ------------------------------------------------------------------ stage table

    def _steps(self, upload: bool | None, force_reupload: bool) -> list[tuple[StoryStatus, str, Callable[..., Outcome]]]:
        return [
            (S.VALIDATED, "validate_input", self.validate_input),
            (S.SCRIPT_GENERATED, "generate_story", self.generate_story),
            (S.SCRIPT_APPROVED, "validate_story", self.validate_story),
            (S.VISUAL_BIBLE_CREATED, "create_bibles", self.create_bibles),
            (S.AUDIO_GENERATED, "generate_audio", self.generate_audio),
            (S.IMAGES_GENERATED, "generate_images", self.generate_images),
            (S.VIDEO_RENDERED, "render_video", self.render_video),
            (S.THUMBNAIL_GENERATED, "generate_thumbnail", self.generate_thumbnail),
            (S.QUALITY_CHECKED, "run_quality_checks", self.run_quality_checks),
            (S.READY_TO_UPLOAD, "approval_gate", self.approval_gate),
            (S.UPLOADED, "upload_youtube",
             lambda m, s, p: self.upload_youtube(m, s, p, requested=upload, force_reupload=force_reupload)),
            (S.PUBLISHED, "verify_youtube_processing", self.verify_youtube_processing),
        ]

    # ------------------------------------------------------------------ stages

    def validate_input(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        VoiceGenerator(self.ctx).voice_config(story)  # raises if no voice is configured
        self.ctx.store.write_config_snapshot(story.story_id)
        stages.transition(manifest, S.VALIDATED)
        return Outcome.CONTINUE

    def generate_story(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        generated = StoryGenerator(self.ctx).generate(story, manifest)
        self._apply_script(manifest, generated, paths, adjustments=manifest.script.duration_adjustments)
        stages.transition(manifest, S.SCRIPT_GENERATED)
        return Outcome.CONTINUE

    def validate_story(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        script = manifest.story_script
        narration = manifest.audio.narration_duration_seconds
        wpm = script.word_count / (narration / 60) if narration and manifest.script.duration_adjustments else None
        report = validate_script(script, story, plan_story(story, self.ctx.settings, words_per_minute=wpm),
                                 self.ctx.settings, self.ctx.styles.forbidden)
        manifest.script.validation = report.as_dict()
        if not report.ok:
            raise ScriptGenerationError(f"script failed validation: {'; '.join(report.errors)}")
        safety = SafetyChecker(self.ctx).check_script(script, story, manifest)
        manifest.quality.checks = [c for c in manifest.quality.checks if c.check_type != "script_safety"]
        from kids_story_factory.models import QualityCheck

        manifest.quality.checks.append(QualityCheck(check_type="script_safety", status="FAIL" if safety.blocked else "PASS",
                                                    score=safety.score, details=safety.as_dict()))
        if safety.blocked:
            raise SafetyBlocked(f"SAFETY_BLOCKED: {safety.summary()}", safety)
        originality = OriginalityChecker(self.ctx.db, self.ctx.settings.quality.originality_max_similarity)
        result = originality.check(manifest.story_id, script, manifest.content_type.value)
        if result.status == "FAIL":
            raise BlockedError(ErrorCode.ORIGINALITY_BLOCKED,
                               f"story too similar to {result.details['closest'][:1]} "
                               f"(similarity {result.details['max_similarity']})")
        originality.register(manifest.story_id, script, manifest.content_type.value)

        mode = self.ctx.settings.pipeline.script_approval_mode
        if mode is ApprovalMode.HUMAN_APPROVAL and not manifest.script.approved:
            log_event(logger, "script awaiting human approval (approve --story-id ID --script)",
                      story_id=manifest.story_id, stage="validate_story")
            return Outcome.STOP
        if mode is ApprovalMode.AUTO and not manifest.script.approved:
            manifest.script.approved, manifest.script.approved_by = True, "AUTO"
            manifest.script.approved_at = utc_now_iso()
        stages.transition(manifest, S.SCRIPT_APPROVED)
        return Outcome.CONTINUE

    def create_bibles(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        profile = profile_for(self.ctx.settings, story.content_type)
        # Without a visual_style a documentary gets its own default, never the kids 3D storybook look
        result = self.ctx.styles.build(story.visual_style, default_style=profile.default_style)
        for warning in result.warnings:
            log_event(logger, warning, logging.WARNING, story_id=manifest.story_id, stage="create_visual_bible")
        manifest.visual_bible = result.bible
        manifest.visual_bible_info.hash = result.bible.content_hash()
        manifest.visual_bible_info.generated_at = utc_now_iso()
        manifest.visual_bible_info.provider = "styles.yaml"
        manifest.visual_bible_info.prompt_version = result.bible.styles_version
        manifest.visual_bible_info.path = str(paths.visual_bible)
        atomic_write_json(paths.visual_bible, result.bible.model_dump(mode="json"))

        script = manifest.story_script
        bible_input = sha256_parts([c.model_dump() for c in script.characters], [s.visual_description for s in script.scenes],
                                   story.protagonist, story.supporting_characters, result.bible.label,
                                   self.ctx.prompts.get(profile.prompt("character_bible")).version)
        if not (manifest.characters and manifest.character_bible.input_hash == bible_input):
            bible, output = CharacterBibleBuilder(self.ctx).create(story, manifest)
            manifest.characters = bible.characters
            manifest.character_bible.hash = bible.content_hash()
            manifest.character_bible.input_hash = bible_input
            manifest.character_bible.model = output.result.model
            manifest.character_bible.provider = output.result.provider
            manifest.character_bible.prompt_version = output.prompt_version
            manifest.character_bible.generated_at = utc_now_iso()
            manifest.character_bible.path = str(paths.character_bible)
            atomic_write_json(paths.character_bible, bible.model_dump(mode="json"))
        stages.transition(manifest, S.VISUAL_BIBLE_CREATED)
        return Outcome.CONTINUE

    def generate_audio(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        VoiceGenerator(self.ctx).generate_all(manifest, story, paths)
        self._save(manifest)
        timeline = build_timeline(manifest, self.ctx.settings)
        window = plan_story(story, self.ctx.settings).window
        measured = timeline.total_duration
        check = {"measured_seconds": round(measured, 2), "narration_seconds": round(sum(timeline.durations), 2),
                 "target_seconds": window.target_seconds, "min_seconds": window.min_seconds,
                 "max_seconds": window.max_seconds, "in_range": window.contains(measured),
                 "adjustments": manifest.script.duration_adjustments, "checked_at": utc_now_iso()}
        manifest.audio.duration_check = {**manifest.audio.duration_check, **check}
        manifest.audio.narration_duration_seconds = round(sum(s.audio_duration for s in timeline.scenes), 3)
        if check["in_range"]:
            stages.transition(manifest, S.AUDIO_GENERATED)
            return Outcome.CONTINUE

        log_event(logger, f"DURATION_OUT_OF_RANGE: {measured:.1f}s not in {window.min_seconds}-{window.max_seconds}s",
                  logging.WARNING, story_id=manifest.story_id, stage="generate_audio",
                  error_code=ErrorCode.DURATION_OUT_OF_RANGE.value)
        manifest.history.append(StageEvent(stage="duration_check", status=ErrorCode.DURATION_OUT_OF_RANGE.value,
                                           started_at=utc_now_iso(), finished_at=utc_now_iso(),
                                           error=f"measured {measured:.1f}s"))
        if manifest.script.duration_adjustments >= self.ctx.settings.story.max_duration_adjustments:
            raise BlockedError(ErrorCode.DURATION_OUT_OF_RANGE,
                               f"DURATION_OUT_OF_RANGE after {manifest.script.duration_adjustments} rewrites: "
                               f"{measured:.1f}s (acceptable {window.min_seconds}-{window.max_seconds}s)")
        generated = StoryGenerator(self.ctx).adjust_length(story, manifest, measured)
        self._apply_script(manifest, generated, paths, adjustments=manifest.script.duration_adjustments + 1)
        stages.rewind_to(manifest, S.SCRIPT_GENERATED)
        return Outcome.RESTART

    def generate_images(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        generator = ImageGenerator(self.ctx)
        script = manifest.story_script
        bible = manifest.character_bible_model
        visual_bible = manifest.visual_bible
        assert visual_bible is not None

        # Second textual safety validation, before paying for any image.
        prompts, scan = {}, {}
        for scene in script.scenes:
            prompt, _ = generator.scene_prompt(scene, visual_bible, bible, {}, manifest)
            prompts[f"scene_{scene.scene_number}"] = prompt.text
            scan[f"scene_{scene.scene_number}"] = " ".join(
                [scene.visual_description, scene.environment, scene.emotion, scene.composition])
        scan.update({f"character_{c.name}": c.to_prompt_text() for c in bible.characters})
        safety = SafetyChecker(self.ctx).check_image_prompts(prompts, story, manifest, scan_texts=scan)
        if safety.blocked:
            raise SafetyBlocked(f"SAFETY_BLOCKED (image prompts): {safety.summary()}", safety)

        references = generator.ensure_character_references(manifest, visual_bible, bible, paths)
        self._save(manifest)
        generator.generate_all(manifest, paths=paths, references=references, on_scene_done=lambda _n: self._save(manifest))
        for scene in script.scenes:
            image = manifest.scene(scene.scene_number).image
            if image:
                self.ctx.db.upsert_scene(manifest.story_id, scene.scene_number, image_path=image.path, status="IMAGE_READY")
        manifest.images = [{"scene_number": p.scene_number, "path": p.image.path, "prompt_hash": p.image.prompt_hash,
                            "model": p.image.model, "size": p.image.size, "created_at": p.image.created_at}
                           for p in manifest.scenes if p.image]
        atomic_write_json(paths.prompts, {
            "prompt_set_version": self.ctx.prompts.prompt_set_version, "prompt_versions": self.ctx.prompts.versions(),
            "prompts_fingerprint": self.ctx.prompts.fingerprint(),
            "character_references": {e["name"]: e["prompt"] for e in manifest.character_references},
            "scenes": {p.scene_number: p.image.prompt for p in manifest.scenes if p.image},
        })
        stages.transition(manifest, S.IMAGES_GENERATED)
        return Outcome.CONTINUE

    def render_video(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        timeline = build_timeline(manifest, self.ctx.settings)
        for timing in timeline.scenes:
            manifest.scene(timing.scene_number).timeline = timing.as_dict()
        mixer = AudioMixer(self.ctx.settings, self.ctx.providers.ffmpeg)
        duration_check = manifest.audio.duration_check
        manifest.audio = mixer.mix(manifest, story.music_mood, timeline, paths,
                                   music=self._generated_music(manifest, story, paths))
        manifest.audio.duration_check = {**duration_check, **manifest.audio.duration_check}
        self._save(manifest)
        manifest.video = self._render_engine(manifest, story, timeline, paths)
        stages.transition(manifest, S.VIDEO_RENDERED)
        return Outcome.CONTINUE

    def _render_engine(self, manifest: Manifest, story: StoryInput, timeline: Any, paths: StoryPaths) -> Any:
        """HyperFrames (motion graphics) when enabled; the ffmpeg Ken Burns render otherwise or as the fallback."""
        settings = self.ctx.settings
        # a story keeps the engine it was first rendered with (project rule: engine/version changes apply to
        # new videos only); an ffmpeg render that was a HyperFrames fallback may try HyperFrames again
        current = manifest.video
        legacy_ffmpeg = (current.validated and current.render_hash and current.engine != "hyperframes"
                         and "engine_fallback" not in current.validation)
        if settings.video.engine != "hyperframes" or legacy_ffmpeg:
            return VideoRenderer(self.ctx).render(manifest, timeline, paths)
        try:
            manifest.motion_graphics = MotionGraphicsPlanner(self.ctx).plan(manifest, story)
            self._save(manifest)
            return HyperFramesRenderer(self.ctx).render(manifest, story, timeline, manifest.motion_graphics, paths)
        except (HyperFramesError, OSError) as exc:
            if not settings.hyperframes.fallback_to_ffmpeg:
                raise RenderError(f"HyperFrames render failed: {exc}") from exc
            log_event(logger, f"HyperFrames render failed, using the ffmpeg render instead: {exc}", logging.WARNING,
                      story_id=manifest.story_id, stage="render_video")
            info = VideoRenderer(self.ctx).render(manifest, timeline, paths)
            info.validation = {**info.validation, "engine_fallback": str(exc)[:800]}
            return info

    def _generated_music(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> LicensedAsset | None:
        """AI music for the story; a failed generation falls back to the licensed library (unless music.required)."""
        try:
            return MusicComposer(self.ctx).track(manifest, story, paths)
        except (ProviderError, MusicGenerationError, FFmpegError) as exc:
            if self.ctx.settings.music.required:
                raise
            log_event(logger, f"music generation failed, using the licensed library instead: {exc}", logging.WARNING,
                      story_id=manifest.story_id, stage="generate_music")
            return None

    def generate_thumbnail(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        images = ImageGenerator(self.ctx)
        references = {}
        if manifest.visual_bible:
            references = images.ensure_character_references(manifest, manifest.visual_bible,
                                                            manifest.character_bible_model, paths)
        manifest.thumbnail = ThumbnailGenerator(self.ctx).generate(manifest, paths, references)
        stages.transition(manifest, S.THUMBNAIL_GENERATED)
        return Outcome.CONTINUE

    def run_quality_checks(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        manifest.quality = QualityGate(self.ctx).run(manifest, story)
        if not manifest.quality.passed:
            raise BlockedError(ErrorCode.QUALITY_GATE_FAILED, "; ".join(manifest.quality.blocked_reasons))
        stages.transition(manifest, S.QUALITY_CHECKED)
        return Outcome.CONTINUE

    def approval_gate(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        if approval_mode(self.ctx, story) is ApprovalMode.AUTO and not manifest.approval.approved:
            manifest.approval.approved, manifest.approval.approved_by = True, "AUTO"
            manifest.approval.approved_at = utc_now_iso()
        if not manifest.approval.approved:
            log_event(logger, "quality gate passed; awaiting human approval (approve --story-id ID)",
                      story_id=manifest.story_id, stage="approval_gate")
            return Outcome.STOP
        stages.transition(manifest, S.READY_TO_UPLOAD)
        return Outcome.CONTINUE

    def upload_youtube(self, manifest: Manifest, story: StoryInput, paths: StoryPaths, *, requested: bool | None,
                       force_reupload: bool) -> Outcome:
        settings = self.ctx.settings
        wants_upload = settings.pipeline.enable_upload if requested is None else (requested and settings.pipeline.enable_upload)
        if settings.mode is Mode.DEV or not wants_upload:
            if manifest.status is S.READY_TO_UPLOAD:
                log_event(logger, "ready to upload (automatic upload disabled)", story_id=manifest.story_id,
                          stage="upload_youtube")
                return Outcome.STOP
        uploader = YouTubeUploader(self.ctx)
        if manifest.status is S.READY_TO_UPLOAD:
            reasons = uploader.guard(manifest, story)
            if reasons:
                raise UploadBlocked(reasons)
            metadata = uploader.prepare_metadata(manifest, story)
            stages.transition(manifest, S.UPLOADING)
            self._save(manifest)
        else:  # resuming an interrupted UPLOADING state
            metadata = uploader.prepare_metadata(manifest, story)
        uploader.upload(Path(manifest.video.path or ""), metadata, manifest=manifest,
                        allow_reupload_after_uncertain=force_reupload)
        stages.transition(manifest, S.UPLOADED)
        return Outcome.CONTINUE

    def verify_youtube_processing(self, manifest: Manifest, story: StoryInput, paths: StoryPaths) -> Outcome:
        if manifest.status is S.UPLOADED:
            stages.transition(manifest, S.YOUTUBE_PROCESSING)
            self._save(manifest)
        video_id = manifest.youtube.video_id
        if not video_id:
            raise ProviderError("no YouTube video id recorded", provider="youtube", retryable=False)
        status = ProcessingMonitor(self.ctx).wait(manifest, video_id, on_poll=lambda _s: self._save(manifest))
        manifest.youtube.upload_state = "PROCESSED"
        self.ctx.db.upsert_upload(manifest.story_id, processing_status=status.processing_status,
                                  upload_status=status.upload_status, privacy_status=status.privacy_status,
                                  state="PROCESSED")
        stages.transition(manifest, S.PUBLISHED)
        return Outcome.CONTINUE

    # ------------------------------------------------------------------ internals

    def _apply_script(self, manifest: Manifest, generated: Any, paths: StoryPaths, adjustments: int) -> None:
        script = generated.script
        manifest.script.data = script
        manifest.script.path = str(paths.script)
        manifest.script.hash = sha256_parts(script.model_dump(mode="json"))
        manifest.script.provider = generated.output.result.provider
        manifest.script.model = generated.output.result.model
        manifest.script.prompt_version = generated.output.prompt_version
        manifest.script.input_hash = generated.output.input_hash
        manifest.script.generated_at = utc_now_iso()
        manifest.script.attempts += generated.attempts
        manifest.script.duration_adjustments = adjustments
        manifest.script.validation = generated.report.as_dict()
        manifest.title = script.title
        atomic_write_json(paths.script, script.model_dump(mode="json"))
        numbers = {s.scene_number for s in script.scenes}
        manifest.scenes = [p for p in manifest.scenes if p.scene_number in numbers]
        for scene in script.scenes:
            manifest.scene(scene.scene_number)
            self.ctx.db.upsert_scene(manifest.story_id, scene.scene_number, narration=scene.narration)
        self.ctx.db.delete_scenes_above(manifest.story_id, max(numbers))

    def _load_or_create(self, story: StoryInput) -> Manifest:
        manifest = self.ctx.store.load(story.story_id)
        if manifest is None:
            manifest = self.ctx.store.create(story, self.ctx.prompts.prompt_set_version)
            log_event(logger, "manifest created", story_id=story.story_id, stage="validate_input")
        elif manifest.input_hash != story.creative_hash():
            base = stages.resume_point(manifest)
            if stages.index_of(base) >= stages.index_of(stages.UPLOAD_BOUNDARY):
                log_event(logger, "creative input changed after upload; ignoring changes for this story",
                          logging.WARNING, story_id=story.story_id, stage="validate_input")
                return manifest
            log_event(logger, "creative input changed; restarting from PENDING (valid artifacts are reused by hash)",
                      logging.WARNING, story_id=story.story_id, stage="validate_input")
            stages.rewind_to(manifest, S.PENDING)
            manifest.input_hash = story.creative_hash()
            manifest.script.approved = False
            manifest.approval.approved = False
            manifest.quality.passed = None
        manifest.input = story.model_dump(mode="json")
        manifest.content_type = story.content_type
        manifest.language = story.language
        manifest.target_age = {"min": story.age_min, "max": story.age_max}
        manifest.duration_target_seconds = story.duration_target_seconds
        return manifest

    def _require(self, story_id: str) -> Manifest:
        manifest = self.ctx.store.load(story_id)
        if manifest is None:
            raise KeyError(f"story {story_id} has no manifest yet")
        return manifest

    def _run_stage(self, manifest: Manifest, story: StoryInput, paths: StoryPaths, stage_name: str,
                   fn: Callable[[Manifest, StoryInput, StoryPaths], Outcome]) -> Outcome:
        started = time.monotonic()
        event = StageEvent(stage=stage_name, status="RUNNING", started_at=utc_now_iso())
        run_id = self.ctx.db.start_run(manifest.story_id, stage_name)
        log_event(logger, "stage started", story_id=manifest.story_id, stage=stage_name, status="started")
        error: Exception | None = None
        try:
            outcome = fn(manifest, story, paths)
        except Exception as exc:  # noqa: BLE001 - every failure is mapped to a pipeline state
            error = exc
            outcome = Outcome.STOP
            self._handle_failure(manifest, stage_name, exc)
        duration_ms = int((time.monotonic() - started) * 1000)
        event.finished_at, event.duration_ms = utc_now_iso(), duration_ms
        event.status = "FAILED" if error else ("SUCCESS" if outcome is Outcome.CONTINUE else outcome.value.upper())
        event.error = str(error)[:1000] if error else None
        manifest.history.append(event)
        self.ctx.db.finish_run(run_id, event.status, duration_ms, event.error,
                               {"status": manifest.status.value, "cost_usd": manifest.cost.total_usd})
        log_event(logger, f"stage {event.status.lower()} -> {manifest.status}", logging.ERROR if error else logging.INFO,
                  story_id=manifest.story_id, stage=stage_name, status=event.status.lower(), duration_ms=duration_ms,
                  cost_usd=round(manifest.cost.total_usd, 4), error_code=manifest.error_code if error else None)
        self._save(manifest)
        return outcome

    def _handle_failure(self, manifest: Manifest, stage_name: str, exc: Exception) -> None:
        if isinstance(exc, BudgetExceeded):
            state, code = S.BLOCKED, ErrorCode.BUDGET_EXCEEDED
        elif isinstance(exc, SafetyBlocked):
            state, code = S.BLOCKED, ErrorCode.SAFETY_BLOCKED
        elif isinstance(exc, BlockedError):
            state, code = S.BLOCKED, exc.code
        elif isinstance(exc, UploadBlocked):
            state, code = S.BLOCKED, ErrorCode.QUALITY_GATE_FAILED
        elif isinstance(exc, UploadUncertain):
            state, code = S.BLOCKED, ErrorCode.UPLOAD_UNCERTAIN
        elif isinstance(exc, ProcessingFailed):
            state, code = S.FAILED, ErrorCode.YOUTUBE_PROCESSING_FAILED
        elif isinstance(exc, ProcessingTimeout):
            state, code = S.RETRY_PENDING, ErrorCode.PROVIDER_ERROR
        elif isinstance(exc, ImageGenerationError | NarrationError):
            state, code = S.RETRY_PENDING, ErrorCode.PROVIDER_ERROR
        elif isinstance(exc, ProviderError) and exc.is_quota_error:
            state, code = S.RETRY_PENDING, ErrorCode.YOUTUBE_QUOTA_EXCEEDED  # resume after the daily reset
        elif isinstance(exc, ProviderError):
            state, code = (S.RETRY_PENDING if exc.retryable else S.FAILED), ErrorCode.PROVIDER_ERROR
        elif isinstance(exc, ScriptGenerationError | CharacterBibleError):
            state, code = S.FAILED, ErrorCode.VALIDATION_ERROR
        elif isinstance(exc, FFmpegError | RenderError | MixError | ThumbnailError):
            state, code = S.FAILED, ErrorCode.INTERNAL_ERROR
        else:
            state, code = S.FAILED, ErrorCode.INTERNAL_ERROR
        level = logging.ERROR
        logger.log(level, f"{type(exc).__name__}: {exc}", exc_info=not isinstance(exc, BlockedError | SafetyBlocked |
                                                                                   BudgetExceeded | UploadBlocked),
                   extra={"story_id": manifest.story_id, "stage": stage_name, "error_code": code.value})
        stages.fail(manifest, state, code.value, f"{stage_name}: {exc}")

    def _save(self, manifest: Manifest) -> None:
        with self._manifest_lock:
            path = self.ctx.store.save(manifest)
            paths = self.ctx.store.paths(manifest.story_id)
            self.ctx.db.upsert_story(
                manifest.story_id, title=manifest.title, status=manifest.status.value, error_code=manifest.error_code,
                started_at=manifest.started_at, completed_at=manifest.completed_at,
                script_path=manifest.script.path, manifest_path=str(path),
                audio_path=manifest.audio.mix_path, thumbnail_path=manifest.thumbnail.path,
                video_path=manifest.video.path, youtube_video_id=manifest.youtube.video_id,
                youtube_url=manifest.youtube.url, error_message=manifest.error_message,
                retry_count=manifest.retry_count, estimated_cost=round(manifest.cost.total_usd, 4),
                input_hash=manifest.input_hash, content_type=manifest.content_type.value,
            )
            _ = paths

    def _finalize(self, manifest: Manifest) -> None:
        if manifest.status in (S.READY_TO_UPLOAD, S.PUBLISHED) and not manifest.completed_at:
            manifest.completed_at = utc_now_iso()
        if manifest.status is S.PUBLISHED:
            manifest.completed_at = utc_now_iso()
        self._save(manifest)
        self.sync_sheet([manifest])
        log_event(logger, f"story finished run with status {manifest.status} (cost ${manifest.cost.total_usd:.4f})",
                  story_id=manifest.story_id, stage="finalize", status=manifest.status.value,
                  cost_usd=round(manifest.cost.total_usd, 4))

    def _sheet_source(self, reference: str, content_type: ContentType) -> Any:
        """Cached source of one content type's tab; every Google tab shares one authorized client."""
        cache: dict[tuple[str, ContentType], Any] = self.ctx.extra.setdefault("sheet_sources", {})
        source = cache.get((reference, content_type))
        if source is None:
            service = next((getattr(s, "_service", None) for s in cache.values() if getattr(s, "_service", None)),
                           None)
            source = source_for(self.ctx.settings, content_type, reference, service=service)
            cache[(reference, content_type)] = source
        return source

    def _sheet_update(self, m: Manifest) -> dict[str, Any]:
        return {
            "status": m.status.value if not m.error_code else f"{m.status.value}:{m.error_code}",
            "started_at": m.started_at, "completed_at": m.completed_at, "script_path": m.script.path,
            "manifest_path": str(self.ctx.store.paths(m.story_id).manifest_index), "audio_path": m.audio.mix_path,
            "thumbnail_path": m.thumbnail.path, "video_path": m.video.path, "youtube_video_id": m.youtube.video_id,
            "youtube_url": m.youtube.url, "error_message": m.error_message, "retry_count": m.retry_count,
            "estimated_cost": round(m.cost.total_usd, 4),
            **({"publication_status": {"public": "PUBLISHED", "unlisted": "UNLISTED", "private": "PRIVATE"}
                .get(m.youtube.privacy_status or "", "PRIVATE")} if m.youtube.video_id else {}),
        }

    def _markdown_status(self, updates: dict[str, dict[str, Any]]) -> bool:
        """Documentaries that come from a .md brief report their status next to the file, not in the sheet."""
        from kids_story_factory.spreadsheet.markdown import MarkdownFolderSource

        try:
            return MarkdownFolderSource(self.ctx.settings).write_back(updates)
        except Exception as exc:  # noqa: BLE001 - reporting must never break production
            logger.warning("markdown status write-back skipped: %s", exc)
            return False

    def sync_sheet(self, manifests: list[Manifest]) -> bool:
        """Write each story's status to its own tab (kids stories and documentaries live in different tabs)."""
        settings = self.ctx.settings
        if not settings.pipeline.write_back_spreadsheet:
            return True
        reference = str(self.ctx.extra.get("input_path") or settings.paths.input)
        groups: dict[ContentType, list[Manifest]] = {}
        for manifest in manifests:
            groups.setdefault(manifest.content_type, []).append(manifest)
        ok = True
        for content_type, group in groups.items():
            updates = {m.story_id: self._sheet_update(m) for m in group}
            with self._sheet_lock:
                if content_type is ContentType.DOCUMENTARY:
                    ok = self._markdown_status(updates) and ok
                try:
                    ok = self._sheet_source(reference, content_type).write_back(updates) and ok
                except Exception as exc:  # noqa: BLE001 - reporting must never break production
                    logger.warning("spreadsheet write-back skipped (%s): %s", content_type.value, exc)
                    ok = False
        return ok
