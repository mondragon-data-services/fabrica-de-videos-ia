"""Processing status polling (section 27): never treat an upload as done until processing succeeded."""

from __future__ import annotations

import time
from collections.abc import Callable

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Manifest, ProcessingStatus
from kids_story_factory.pipeline.retry import ProviderError, call_with_retry
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.utils import utc_now_iso

logger = get_logger(__name__)
TERMINAL = {"succeeded", "failed", "terminated"}


class ProcessingTimeout(RuntimeError):
    pass


class ProcessingFailed(RuntimeError):
    def __init__(self, message: str, status: ProcessingStatus) -> None:
        super().__init__(message)
        self.status = status


class ProcessingMonitor:
    def __init__(self, ctx: ProductionContext, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.ctx = ctx
        self.sleep = sleep
        self.clock = clock

    def wait(self, manifest: Manifest, video_id: str, *, on_poll: Callable[[ProcessingStatus], None] | None = None
             ) -> ProcessingStatus:
        cfg = self.ctx.settings.youtube
        provider = self.ctx.providers.youtube
        deadline = self.clock() + cfg.processing_timeout_minutes * 60
        interval = max(1.0, cfg.processing_poll_seconds)
        while True:
            status = call_with_retry(lambda: provider.get_processing_status(video_id), self.ctx.retry_policy,
                                     logger=logger, operation="youtube processing status",
                                     story_id=manifest.story_id, stage="verify_youtube_processing")
            manifest.youtube.processing_status = status.processing_status
            manifest.youtube.upload_status = status.upload_status
            manifest.youtube.privacy_status = status.privacy_status or manifest.youtube.privacy_status
            manifest.youtube.last_checked_at = utc_now_iso()
            if on_poll:
                on_poll(status)
            log_event(logger, f"processing={status.processing_status} upload={status.upload_status}",
                      story_id=manifest.story_id, stage="verify_youtube_processing", youtube_video_id=video_id)
            if status.processing_status == "not_found":
                raise ProviderError(f"video {video_id} not found on the channel", provider="youtube", retryable=False)
            if status.upload_status in {"rejected", "failed", "deleted"} or status.processing_status in {"failed", "terminated"}:
                reason = status.failure_reason or status.rejection_reason or status.processing_status
                raise ProcessingFailed(f"YouTube processing failed: {reason}", status)
            if status.processing_status == "succeeded":
                return status
            if self.clock() >= deadline:
                raise ProcessingTimeout(f"video {video_id} still processing after {cfg.processing_timeout_minutes} min")
            self.sleep(interval)
