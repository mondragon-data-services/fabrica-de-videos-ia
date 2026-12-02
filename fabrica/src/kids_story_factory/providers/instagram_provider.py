"""Instagram Reels through the Instagram API with Facebook Login (Graph API + resumable upload).

    POST {graph}/{version}/{ig-user}/media            media_type=REELS, upload_type=resumable  -> container id
    POST {upload}/ig-api-upload/{version}/{container} the file bytes (headers offset / file_size)
    GET  {graph}/{version}/{container}?fields=status_code,status       until FINISHED
    POST {graph}/{version}/{ig-user}/media_publish    creation_id={container}                  -> media id

The token travels only in the Authorization header and only to the two configured hosts.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from kids_story_factory.config import InstagramCfg
from kids_story_factory.pipeline.retry import ProviderError
from kids_story_factory.providers.base import InstagramProvider

# Graph API error codes that mean "slow down" (app, user and Instagram publishing rate limits)
RATE_LIMIT_CODES = frozenset({4, 9, 17, 32, 613, 80002})
TOKEN_ERROR_CODE = 190


class _ProgressFile:
    """File wrapper that reports how much was sent; requests streams it and reads its length for Content-Length."""

    def __init__(self, path: Path, progress: Callable[[float], None] | None) -> None:
        self._handle = path.open("rb")
        self._size = path.stat().st_size
        self._sent = 0
        self._progress = progress

    def __len__(self) -> int:
        return self._size

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        self._sent += len(chunk)
        if self._progress and self._size:
            self._progress(min(1.0, self._sent / self._size))
        return chunk

    def close(self) -> None:
        self._handle.close()


def graph_error(response: requests.Response, operation: str) -> ProviderError:
    """Graph API error body -> ProviderError with a plain reason (the token never appears in it)."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    debug = body.get("debug_info") if isinstance(body.get("debug_info"), dict) else {}
    code = error.get("code")
    message = error.get("error_user_msg") or error.get("message") or debug.get("message") or response.text[:300]
    if debug.get("type"):  # upload host errors: ProcessingFailedError, PartialRequestError...
        message = f"{message} ({debug['type']}, retriable={bool(debug.get('retriable'))})"
    rate_limited = code in RATE_LIMIT_CODES or response.status_code == 429
    retryable = (rate_limited or response.status_code >= 500 or bool(error.get("is_transient"))
                 or bool(debug.get("retriable")))
    if code == TOKEN_ERROR_CODE:
        retryable = False
        message = f"o acesso ao Instagram expirou ou foi revogado; reconecte o Instagram em Conexões. {message}"
    exc = ProviderError(f"Instagram {operation} failed: {message}", provider="instagram",
                        status_code=response.status_code, retryable=retryable, request_id=error.get("fbtrace_id"))
    exc.reason = "rateLimitExceeded" if rate_limited else (f"code{code}" if code is not None else "")
    return exc


class InstagramGraphProvider(InstagramProvider):
    name = "instagram"

    def __init__(self, cfg: InstagramCfg, access_token: str, ig_user_id: str,
                 session: requests.Session | None = None) -> None:
        if not access_token or not ig_user_id:
            raise ProviderError("Instagram is not connected (no token)", provider="instagram", retryable=False)
        self.cfg = cfg
        self._token = access_token
        self.ig_user_id = ig_user_id
        self._session = session or requests.Session()

    # ------------------------------------------------------------------ plumbing

    def _url(self, path: str) -> str:
        return f"{self.cfg.graph_host.rstrip('/')}/{self.cfg.api_version}/{path.lstrip('/')}"

    def _call(self, method: str, path: str, operation: str, *, params: dict[str, Any] | None = None,
              data: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = self._session.request(method, self._url(path), params=params, data=data,
                                             headers={"Authorization": f"Bearer {self._token}"},
                                             timeout=self.cfg.request_timeout_seconds)
        except requests.RequestException as exc:
            raise ProviderError(f"Instagram {operation} failed: {type(exc).__name__}", provider="instagram",
                                retryable=True) from exc
        if response.status_code != 200:
            raise graph_error(response, operation)
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError(f"Instagram {operation} returned no JSON", provider="instagram",
                                status_code=response.status_code, retryable=True) from exc
        if not isinstance(body, dict) or isinstance(body.get("error"), dict):
            raise graph_error(response, operation)
        return body

    # ------------------------------------------------------------------ reads

    def account(self) -> dict[str, Any]:
        body = self._call("GET", self.ig_user_id, "account", params={"fields": "id,username"})
        return {"id": str(body.get("id", "")), "username": body.get("username", "")}

    def publishing_quota(self) -> dict[str, int]:
        body = self._call("GET", f"{self.ig_user_id}/content_publishing_limit", "publishing limit",
                          params={"fields": "quota_usage,config"})
        row = (body.get("data") or [{}])[0]
        return {"used": int(row.get("quota_usage", 0)), "total": int((row.get("config") or {}).get("quota_total", 0))}

    def container_status(self, container_id: str) -> tuple[str, str]:
        body = self._call("GET", container_id, "container status", params={"fields": "status_code,status"})
        return str(body.get("status_code", "")), str(body.get("status", ""))

    def media_info(self, media_id: str) -> dict[str, Any]:
        return self._call("GET", media_id, "media info", params={"fields": "id,permalink,caption,timestamp"})

    def recent_media(self, limit: int = 10) -> list[dict[str, Any]]:
        body = self._call("GET", f"{self.ig_user_id}/media", "recent media",
                          params={"fields": "id,permalink,caption,timestamp", "limit": limit})
        return list(body.get("data") or [])

    # ------------------------------------------------------------------ writes

    def create_reel_container(self, *, caption: str, share_to_feed: bool, thumb_offset_ms: int,
                              video_url: str | None = None) -> str:
        data: dict[str, Any] = {"media_type": "REELS", "caption": caption,
                                "share_to_feed": "true" if share_to_feed else "false"}
        if video_url:
            data["video_url"] = video_url
        else:
            data["upload_type"] = "resumable"
        if thumb_offset_ms > 0:
            data["thumb_offset"] = int(thumb_offset_ms)
        body = self._call("POST", f"{self.ig_user_id}/media", "create container", data=data)
        container_id = str(body.get("id") or "")
        if not container_id:
            raise ProviderError("Instagram did not return a container id", provider="instagram", retryable=False)
        return container_id

    def upload_video(self, container_id: str, video_path: Path, *,
                     progress: Callable[[float], None] | None = None) -> None:
        if not video_path.exists():
            raise ProviderError(f"video not found: {video_path}", provider="instagram", retryable=False)
        url = f"{self.cfg.upload_host.rstrip('/')}/ig-api-upload/{self.cfg.api_version}/{container_id}"
        if urlparse(url).scheme != "https":
            raise ProviderError("refusing to send the Instagram token to a non-HTTPS upload host",
                                provider="instagram", retryable=False)
        body = _ProgressFile(video_path, progress)
        try:
            response = self._session.post(
                url, data=body, timeout=self.cfg.upload_timeout_seconds,
                headers={"Authorization": f"OAuth {self._token}", "offset": "0", "file_size": str(len(body)),
                         "Content-Type": "application/octet-stream"})
        except requests.RequestException as exc:
            raise ProviderError(f"Instagram upload failed: {type(exc).__name__}", provider="instagram",
                                retryable=True) from exc
        finally:
            body.close()
        try:
            result = response.json()
        except ValueError:
            result = {}
        if response.status_code != 200 or not (isinstance(result, dict) and result.get("success")):
            raise graph_error(response, "upload")

    def publish(self, container_id: str) -> str:
        body = self._call("POST", f"{self.ig_user_id}/media_publish", "publish", data={"creation_id": container_id})
        media_id = str(body.get("id") or "")
        if not media_id:
            raise ProviderError("Instagram did not return a media id", provider="instagram", retryable=False)
        return media_id
