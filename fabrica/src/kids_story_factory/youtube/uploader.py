"""Resilient, duplicate-proof YouTube upload (sections 26–27, 55, 65).

Guarantees:
- never uploads unless upload is enabled, the mode allows it, the quality gate passed and approval exists;
- the intent (marker) is persisted BEFORE the upload starts and the video id IMMEDIATELY after;
- a story with a known video id is never uploaded again automatically;
- after a crash mid-upload the channel is searched for the marker before anything else happens.
"""

from __future__ import annotations

from pathlib import Path

from kids_story_factory.config import ApprovalMode, Mode
from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Manifest, StoryInput, UploadResult
from kids_story_factory.pipeline.checkpoints import file_is_valid
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import ProviderError, call_with_retry
from kids_story_factory.utils import utc_now_iso
from kids_story_factory.youtube.metadata import YouTubeMetadata, build_metadata, validate_metadata

logger = get_logger(__name__)


class UploadBlocked(RuntimeError):
    def __init__(self, reasons: list[str]) -> None:
        super().__init__("upload blocked: " + "; ".join(reasons))
        self.reasons = reasons


class UploadUncertain(RuntimeError):
    """A previous upload started but its result is unknown; human confirmation is required."""


def approval_mode(ctx: ProductionContext, story: StoryInput) -> ApprovalMode:
    return ApprovalMode(story.approval_mode) if story.approval_mode else ctx.settings.pipeline.approval_mode


class YouTubeUploader:
    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx

    def guard(self, manifest: Manifest, story: StoryInput) -> list[str]:
        settings = self.ctx.settings
        reasons = []
        if settings.mode is Mode.DEV:
            reasons.append("DEV mode never publishes")
        if not settings.pipeline.enable_upload:
            reasons.append("pipeline.enable_upload is false")
        if manifest.quality.passed is not True:
            reasons.append("quality gate has not passed")
        if approval_mode(self.ctx, story) is ApprovalMode.HUMAN_APPROVAL and not manifest.approval.approved:
            reasons.append("human approval pending (run: approve --story-id)")
        if not manifest.video.validated or not file_is_valid(manifest.video.path, manifest.video.file_hash):
            reasons.append("final video missing, invalid or modified")
        if not manifest.thumbnail.validated or not file_is_valid(manifest.thumbnail.path):
            reasons.append("thumbnail missing or invalid")
        if manifest.cost.total_usd > settings.budget.max_story_cost_usd:
            reasons.append("story budget exceeded")
        if story.publication_status.upper() == "SKIP":
            reasons.append("row marked SKIP")
        return reasons

    def _persist(self, manifest: Manifest) -> None:
        self.ctx.store.save(manifest)

    def upload(self, video: Path, metadata: YouTubeMetadata, *, manifest: Manifest,
               allow_reupload_after_uncertain: bool = False) -> UploadResult:
        provider = self.ctx.providers.youtube
        story_id = manifest.story_id
        record = self.ctx.db.get_upload(story_id)

        known_id = manifest.youtube.video_id or (record or {}).get("video_id")
        if known_id:
            log_event(logger, "video already uploaded; skipping upload", story_id=story_id, stage="upload_youtube",
                      youtube_video_id=known_id)
            return UploadResult(video_id=known_id, url=f"https://www.youtube.com/watch?v={known_id}",
                                privacy_status=manifest.youtube.privacy_status or "", upload_status="uploaded")

        if (record and record.get("state") == "UPLOADING") or manifest.youtube.upload_state == "UPLOADING":
            found = call_with_retry(lambda: provider.find_video_by_marker(metadata.marker), self.ctx.retry_policy,
                                    logger=logger, operation="find previous upload", story_id=story_id)
            if found:
                log_event(logger, "recovered video id from interrupted upload", story_id=story_id,
                          stage="upload_youtube", youtube_video_id=found)
                self._record_success(manifest, UploadResult(video_id=found, url=f"https://www.youtube.com/watch?v={found}",
                                                             privacy_status=metadata.privacy_status,
                                                             upload_status="uploaded"), metadata)
                return UploadResult(video_id=found, url=f"https://www.youtube.com/watch?v={found}",
                                    privacy_status=metadata.privacy_status, upload_status="uploaded")
            if not allow_reupload_after_uncertain:
                raise UploadUncertain(
                    f"story {story_id}: a previous upload was interrupted and no video with marker "
                    f"{metadata.marker} was found. Check YouTube Studio, then re-run upload with --force-reupload.")

        manifest.youtube.upload_state = "UPLOADING"
        manifest.youtube.marker = metadata.marker
        manifest.youtube.metadata = metadata.as_dict()
        manifest.youtube.upload_started_at = utc_now_iso()
        self.ctx.db.upsert_upload(story_id, marker=metadata.marker, state="UPLOADING",
                                  video_hash=manifest.video.file_hash, privacy_status=metadata.privacy_status)
        self._persist(manifest)

        chunk = self.ctx.settings.youtube.chunk_size_mb * 1024 * 1024
        last_logged = [-1]

        def progress(fraction: float) -> None:
            pct = int(fraction * 100)
            if pct // 10 != last_logged[0] // 10:
                last_logged[0] = pct
                log_event(logger, f"upload {pct}%", story_id=story_id, stage="upload_youtube")

        try:
            result = provider.upload_video(video, metadata.to_api_body(), chunk_size_bytes=chunk, progress=progress)
        except ProviderError as exc:
            if exc.status_code is not None and 400 <= exc.status_code < 500:
                # Definitive rejection (quota, auth, invalid metadata): the resumable session never completed,
                # so no video resource exists and a later retry may safely upload again.
                manifest.youtube.upload_state = "FAILED"
                manifest.youtube.failure_reason = str(exc)[:500]
                self.ctx.db.upsert_upload(story_id, state="FAILED", failure_reason=str(exc)[:500])
                self._persist(manifest)
            else:
                self.ctx.db.upsert_upload(story_id, failure_reason=str(exc)[:500])
            raise
        except Exception as exc:
            # Unknown outcome (network drop, crash): state stays UPLOADING so the next run searches for the
            # marker on the channel instead of risking a duplicate upload.
            self.ctx.db.upsert_upload(story_id, failure_reason=str(exc)[:500])
            raise
        self._record_success(manifest, result, metadata)
        self._post_upload(manifest, result.video_id, metadata)
        return result

    def _record_success(self, manifest: Manifest, result: UploadResult, metadata: YouTubeMetadata) -> None:
        manifest.youtube.video_id = result.video_id
        manifest.youtube.url = result.url
        manifest.youtube.upload_state = "UPLOADED"
        manifest.youtube.uploaded_at = result.uploaded_at
        manifest.youtube.privacy_status = result.privacy_status or metadata.privacy_status
        manifest.youtube.publish_at = metadata.publish_at
        self.ctx.db.upsert_upload(manifest.story_id, video_id=result.video_id, url=result.url, state="UPLOADED",
                                  privacy_status=manifest.youtube.privacy_status, upload_status=result.upload_status)
        self.ctx.db.upsert_story(manifest.story_id, youtube_video_id=result.video_id, youtube_url=result.url)
        self._persist(manifest)
        log_event(logger, f"uploaded as {result.privacy_status}", story_id=manifest.story_id, stage="upload_youtube",
                  youtube_video_id=result.video_id)

    def _post_upload(self, manifest: Manifest, video_id: str, metadata: YouTubeMetadata) -> None:
        provider = self.ctx.providers.youtube
        if manifest.thumbnail.path and not manifest.youtube.thumbnail_set:
            try:
                call_with_retry(lambda: provider.set_thumbnail(video_id, Path(manifest.thumbnail.path)),
                                self.ctx.retry_policy, logger=logger, operation="thumbnail upload",
                                story_id=manifest.story_id)
                manifest.youtube.thumbnail_set = True
            except ProviderError as exc:
                # Custom thumbnails require a verified channel; not fatal for the video itself.
                log_event(logger, f"thumbnail not set: {exc}", 30, story_id=manifest.story_id, stage="upload_youtube")
        if metadata.playlist_id and not manifest.youtube.playlist_item_added:
            try:
                call_with_retry(lambda: provider.add_to_playlist(video_id, metadata.playlist_id), self.ctx.retry_policy,
                                logger=logger, operation="playlist insert", story_id=manifest.story_id)
                manifest.youtube.playlist_item_added = True
            except ProviderError as exc:
                log_event(logger, f"playlist insert failed: {exc}", 30, story_id=manifest.story_id,
                          stage="upload_youtube")
        self._persist(manifest)

    def prepare_metadata(self, manifest: Manifest, story: StoryInput) -> YouTubeMetadata:
        metadata = build_metadata(manifest, story, self.ctx.settings, self.ctx.prompts)
        errors = validate_metadata(metadata)
        if errors:
            raise UploadBlocked([f"metadata: {e}" for e in errors])
        return metadata
