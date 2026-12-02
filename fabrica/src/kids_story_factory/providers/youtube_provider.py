"""YouTube Data API v3 provider: resumable videos.insert, videos.list polling, thumbnails.set, playlistItems.insert."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from kids_story_factory.logging_config import get_logger
from kids_story_factory.models import ProcessingStatus, UploadResult
from kids_story_factory.pipeline.retry import ProviderError, RetryPolicy, TransientError, call_with_retry
from kids_story_factory.providers.base import YouTubeProvider

logger = get_logger(__name__)


def _translate_http_error(exc: Exception, operation: str) -> ProviderError:
    from googleapiclient.errors import HttpError

    if isinstance(exc, HttpError):
        status = int(getattr(exc.resp, "status", 0) or 0)
        reason = ""
        try:
            reason = exc.error_details[0].get("reason", "") if exc.error_details else ""  # type: ignore[index]
        except (AttributeError, IndexError, TypeError):
            pass
        # quotaExceeded / uploadLimitExceeded come back as 403 and must never be retried in a loop.
        error = ProviderError(f"YouTube {operation} failed: {reason or exc}", provider="youtube", status_code=status)
        error.reason = reason  # type: ignore[attr-defined]
        return error
    if isinstance(exc, OSError | TimeoutError):
        return TransientError(f"YouTube {operation} network error: {type(exc).__name__}", provider="youtube")
    return ProviderError(f"YouTube {operation} unexpected error: {exc}", provider="youtube", retryable=False)


class YouTubeDataAPIProvider(YouTubeProvider):
    name = "youtube"

    def __init__(self, credentials: Any, retry_policy: RetryPolicy) -> None:
        from googleapiclient.discovery import build

        self._service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
        self._retry = retry_policy

    def upload_video(self, video_path: Path, body: dict[str, Any], *, chunk_size_bytes: int,
                     progress: Callable[[float], None] | None = None) -> UploadResult:
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=chunk_size_bytes, resumable=True)
        request = self._service.videos().insert(part=",".join(body.keys()), body=body, media_body=media,
                                                notifySubscribers=False)
        response: dict[str, Any] | None = None
        while response is None:
            def next_chunk() -> Any:
                try:
                    return request.next_chunk()
                except Exception as exc:  # noqa: BLE001 - translated for the retry loop
                    raise _translate_http_error(exc, "videos.insert") from exc

            # Resumable: a retried next_chunk() continues from the last acknowledged byte.
            status, response = call_with_retry(next_chunk, self._retry, logger=logger, operation="youtube upload chunk")
            if status is not None and progress:
                progress(float(status.progress()))
        if "id" not in response:
            raise ProviderError(f"YouTube upload returned no video id: {response}", provider="youtube", retryable=False)
        video_id = response["id"]
        return UploadResult(
            video_id=video_id,
            url=f"https://www.youtube.com/watch?v={video_id}",
            privacy_status=response.get("status", {}).get("privacyStatus", ""),
            upload_status=response.get("status", {}).get("uploadStatus", ""),
            raw=response,
        )

    def get_processing_status(self, video_id: str) -> ProcessingStatus:
        try:
            response = self._service.videos().list(part="processingDetails,status", id=video_id).execute()
        except Exception as exc:  # noqa: BLE001
            raise _translate_http_error(exc, "videos.list") from exc
        items = response.get("items", [])
        if not items:
            return ProcessingStatus(video_id=video_id, processing_status="not_found", raw=response)
        item = items[0]
        processing = item.get("processingDetails", {})
        status = item.get("status", {})
        return ProcessingStatus(
            video_id=video_id,
            processing_status=processing.get("processingStatus", "processing"),
            upload_status=status.get("uploadStatus", ""),
            privacy_status=status.get("privacyStatus", ""),
            failure_reason=processing.get("processingFailureReason", "") or status.get("failureReason", ""),
            rejection_reason=status.get("rejectionReason", ""),
            raw=item,
        )

    def set_thumbnail(self, video_id: str, image_path: Path) -> None:
        from googleapiclient.http import MediaFileUpload

        mimetype = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
        try:
            self._service.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image_path),
                                                                                          mimetype=mimetype)).execute()
        except Exception as exc:  # noqa: BLE001
            raise _translate_http_error(exc, "thumbnails.set") from exc

    def upload_captions(self, video_id: str, caption_path: Path, language: str, name: str) -> None:
        """captions.insert (400 quota units); needs the youtube.force-ssl scope."""
        from googleapiclient.http import MediaFileUpload

        body = {"snippet": {"videoId": video_id, "language": language, "name": name, "isDraft": False}}
        try:
            self._service.captions().insert(part="snippet", body=body, media_body=MediaFileUpload(
                str(caption_path), mimetype="application/octet-stream")).execute()
        except Exception as exc:  # noqa: BLE001
            raise _translate_http_error(exc, "captions.insert") from exc

    def add_to_playlist(self, video_id: str, playlist_id: str) -> None:
        body = {"snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}
        try:
            self._service.playlistItems().insert(part="snippet", body=body).execute()
        except Exception as exc:  # noqa: BLE001
            raise _translate_http_error(exc, "playlistItems.insert") from exc

    def set_privacy(self, video_id: str, privacy_status: str) -> str:
        """videos.update(part=status) replaces the whole status part, so the current values are sent back unchanged."""
        writable = ("privacyStatus", "embeddable", "license", "publicStatsViewable", "publishAt",
                    "selfDeclaredMadeForKids", "containsSyntheticMedia")
        try:
            current = self._service.videos().list(part="status", id=video_id).execute().get("items", [])
            if not current:
                raise ProviderError(f"video {video_id} not found on the channel", provider="youtube", retryable=False)
            status = {k: v for k, v in current[0]["status"].items() if k in writable}
            if "selfDeclaredMadeForKids" not in status and "madeForKids" in current[0]["status"]:
                status["selfDeclaredMadeForKids"] = current[0]["status"]["madeForKids"]
            status["privacyStatus"] = privacy_status
            if privacy_status != "private":
                status.pop("publishAt", None)  # publishAt is only valid for private videos
            response = self._service.videos().update(part="status", body={"id": video_id, "status": status}).execute()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _translate_http_error(exc, "videos.update(status)") from exc
        return response.get("status", {}).get("privacyStatus", "")

    def find_video_by_marker(self, marker: str, max_results: int = 50) -> str | None:
        """Scan the channel uploads playlist (1 quota unit per page) for our idempotency marker."""
        try:
            channels = self._service.channels().list(part="contentDetails", mine=True).execute()
            items = channels.get("items", [])
            if not items:
                return None
            uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
            page = self._service.playlistItems().list(part="snippet", playlistId=uploads,
                                                      maxResults=min(50, max_results)).execute()
        except Exception as exc:  # noqa: BLE001
            raise _translate_http_error(exc, "uploads lookup") from exc
        for item in page.get("items", []):
            snippet = item.get("snippet", {})
            if marker in (snippet.get("description") or ""):
                return snippet.get("resourceId", {}).get("videoId")
        return None
