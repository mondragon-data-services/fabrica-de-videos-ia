"""YouTube upload idempotency, crash recovery and processing polling with the mock channel."""

from pathlib import Path

import pytest

from kids_story_factory.models import Manifest, ProcessingStatus
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.providers.factory import ProviderOverrides
from kids_story_factory.providers.mock import MockYouTubeProvider
from kids_story_factory.youtube.metadata import YouTubeMetadata
from kids_story_factory.youtube.status import ProcessingFailed, ProcessingMonitor, ProcessingTimeout
from kids_story_factory.youtube.uploader import UploadUncertain, YouTubeUploader
from tests.conftest import make_settings


def _meta(marker: str = "ksf:001:abc") -> YouTubeMetadata:
    return YouTubeMetadata(title="T", description=f"D\n\n{marker}", tags=["a"], category_id="22", default_language="pt-BR",
                           default_audio_language="pt-BR", privacy_status="private", made_for_kids=True,
                           contains_synthetic_media=True, marker=marker)


@pytest.fixture
def env(project: Path):
    settings = make_settings(project, mode="STAGING", overrides={"pipeline": {"enable_upload": True},
                                                                 "youtube": {"processing_poll_seconds": 1}})
    channel = MockYouTubeProvider(project / "channel.json", processing_polls=2)
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(youtube=channel))
    video = project / "video.mp4"
    video.write_bytes(b"\x00" * 2048)
    manifest = Manifest(story_id="001", pipeline_version="1", prompt_version="1", input_hash="abc")
    return ctx, channel, video, manifest


def test_upload_persists_id_and_never_duplicates(env):
    ctx, channel, video, manifest = env
    uploader = YouTubeUploader(ctx)
    first = uploader.upload(video, _meta(), manifest=manifest)
    assert manifest.youtube.video_id == first.video_id and manifest.youtube.upload_state == "UPLOADED"
    assert ctx.db.get_upload("001")["video_id"] == first.video_id
    # Even with a fresh manifest object, the DB record prevents a second upload.
    second = uploader.upload(video, _meta(), manifest=Manifest(story_id="001", pipeline_version="1", prompt_version="1"))
    assert second.video_id == first.video_id
    assert len(channel._load()["videos"]) == 1


def test_interrupted_upload_recovers_by_marker(env):
    ctx, channel, video, manifest = env
    # Simulate: upload reached YouTube but the process died before saving the id.
    result = channel.upload_video(video, {"snippet": {"description": "x ksf:001:abc"}, "status": {}}, chunk_size_bytes=1)
    ctx.db.upsert_upload("001", marker="ksf:001:abc", state="UPLOADING")
    manifest.youtube.upload_state = "UPLOADING"
    recovered = YouTubeUploader(ctx).upload(video, _meta(), manifest=manifest)
    assert recovered.video_id == result.video_id
    assert len(channel._load()["videos"]) == 1


def test_interrupted_upload_without_marker_requires_confirmation(env):
    ctx, channel, video, manifest = env
    ctx.db.upsert_upload("001", marker="ksf:001:abc", state="UPLOADING")
    with pytest.raises(UploadUncertain):
        YouTubeUploader(ctx).upload(video, _meta(), manifest=manifest)
    forced = YouTubeUploader(ctx).upload(video, _meta(), manifest=manifest, allow_reupload_after_uncertain=True)
    assert forced.video_id


class _QuotaChannel(MockYouTubeProvider):
    def __init__(self, path):
        super().__init__(path)
        self.fail = True

    def upload_video(self, video_path, body, **kwargs):
        if self.fail:
            from kids_story_factory.pipeline.retry import ProviderError

            error = ProviderError("YouTube videos.insert failed: quotaExceeded", provider="youtube", status_code=403)
            error.reason = "quotaExceeded"
            raise error
        return super().upload_video(video_path, body, **kwargs)


def test_quota_rejection_marks_upload_failed_and_allows_clean_retry(project):
    from kids_story_factory.pipeline.retry import ProviderError

    settings = make_settings(project, mode="STAGING", overrides={"pipeline": {"enable_upload": True}})
    channel = _QuotaChannel(project / "q.json")
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(youtube=channel))
    video = project / "v.mp4"
    video.write_bytes(b"\x00" * 64)
    manifest = Manifest(story_id="Q1", pipeline_version="1", prompt_version="1", input_hash="abc")
    with pytest.raises(ProviderError) as info:
        YouTubeUploader(ctx).upload(video, _meta("ksf:Q1:abc"), manifest=manifest)
    assert info.value.is_quota_error and not info.value.retryable
    assert manifest.youtube.upload_state == "FAILED" and ctx.db.get_upload("Q1")["state"] == "FAILED"
    channel.fail = False
    result = YouTubeUploader(ctx).upload(video, _meta("ksf:Q1:abc"), manifest=manifest)  # no UploadUncertain
    assert result.video_id and len(channel._load()["videos"]) == 1


def test_processing_monitor_waits_for_success(env):
    ctx, channel, video, manifest = env
    uploaded = YouTubeUploader(ctx).upload(video, _meta(), manifest=manifest)
    sleeps = []
    status = ProcessingMonitor(ctx, sleep=sleeps.append).wait(manifest, uploaded.video_id)
    assert status.processing_status == "succeeded" and len(sleeps) == 2
    assert manifest.youtube.processing_status == "succeeded"


class _StuckChannel(MockYouTubeProvider):
    def __init__(self, path, outcome):
        super().__init__(path)
        self.outcome = outcome

    def get_processing_status(self, video_id):
        return ProcessingStatus(video_id=video_id, **self.outcome)


def test_processing_failure_and_timeout(project):
    settings = make_settings(project, overrides={"youtube": {"processing_timeout_minutes": 0.001}})
    manifest = Manifest(story_id="x", pipeline_version="1", prompt_version="1")
    failed = ProductionContext.build(settings, overrides=ProviderOverrides(youtube=_StuckChannel(
        project / "a.json", {"processing_status": "failed", "failure_reason": "transcodeFailed"})))
    with pytest.raises(ProcessingFailed, match="transcodeFailed"):
        ProcessingMonitor(failed, sleep=lambda s: None).wait(manifest, "v")
    clock = iter([0.0, 1000.0, 2000.0])
    stuck = ProductionContext.build(settings, overrides=ProviderOverrides(youtube=_StuckChannel(
        project / "b.json", {"processing_status": "processing"})))
    with pytest.raises(ProcessingTimeout):
        ProcessingMonitor(stuck, sleep=lambda s: None, clock=lambda: next(clock)).wait(manifest, "v")
