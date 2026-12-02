"""ElevenLabs text-to-speech via the official REST API (POST /v1/text-to-speech/{voice_id}).

Synchronous convert endpoint: one request per scene keeps requests small,
makes single-scene regeneration cheap and yields per-scene timings.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import requests

from kids_story_factory.config import Settings
from kids_story_factory.models import MusicResult, TTSResult
from kids_story_factory.pipeline.retry import ProviderError, TransientError
from kids_story_factory.providers.base import MusicProvider, TranscriptionProvider, TTSProvider

_NO_KEY = "ELEVENLABS_API_KEY is not configured"
_ACCEPT = {"mp3": "audio/mpeg", "pcm": "audio/pcm", "wav": "audio/wav", "opus": "audio/opus"}


class ElevenLabsTTSProvider(TTSProvider):
    name = "elevenlabs"

    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        if not settings.secrets.elevenlabs_api_key:
            raise ProviderError(_NO_KEY, provider=self.name, retryable=False)
        self.settings = settings
        self._session = session or requests.Session()
        self._api_key = settings.secrets.elevenlabs_api_key.get_secret_value()

    def synthesize(self, text: str, *, voice_id: str, model_id: str, voice_settings: dict[str, Any],
                   output_format: str, language: str | None = None, previous_text: str | None = None,
                   next_text: str | None = None) -> TTSResult:
        cfg = self.settings.elevenlabs
        if not voice_id:
            raise ProviderError("voice_id is required", provider=self.name, retryable=False)
        if len(text) > cfg.max_characters_per_request:
            raise ProviderError(f"text has {len(text)} characters; limit is {cfg.max_characters_per_request}",
                                provider=self.name, retryable=False)

        body: dict[str, Any] = {"text": text, "model_id": model_id, "voice_settings": voice_settings}
        if language and model_id in cfg.language_code_models:
            body["language_code"] = language.split("-")[0].lower()
        if cfg.supports_stitching(model_id):
            if previous_text:
                body["previous_text"] = previous_text
            if next_text:
                body["next_text"] = next_text

        codec = output_format.split("_")[0]
        if cfg.word_timestamps:
            timed = self._synthesize_with_timestamps(text, body, voice_id=voice_id, model_id=model_id,
                                                     output_format=output_format)
            if timed is not None:
                return timed
        url = f"{cfg.base_url.rstrip('/')}/v1/text-to-speech/{voice_id}"
        try:
            response = self._session.post(
                url,
                params={"output_format": output_format},
                headers={"xi-api-key": self._api_key, "Accept": _ACCEPT.get(codec, "application/octet-stream"),
                         "Content-Type": "application/json"},
                json=body,
                timeout=(15, cfg.timeout_seconds),
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise TransientError(f"ElevenLabs connection problem: {type(exc).__name__}", provider=self.name) from exc

        request_id = response.headers.get("request-id") or response.headers.get("x-request-id")
        if response.status_code != 200:
            retry_after = response.headers.get("retry-after")
            detail = _error_detail(response)
            raise ProviderError(f"ElevenLabs TTS failed: {detail}", provider=self.name,
                                status_code=response.status_code, request_id=request_id,
                                retry_after=float(retry_after) if retry_after and retry_after.isdigit() else None)
        content_type = response.headers.get("content-type", "")
        if "json" in content_type or not response.content:
            raise ProviderError("ElevenLabs returned no audio payload", provider=self.name, retryable=True,
                                request_id=request_id)

        cost_header = response.headers.get("character-cost") or response.headers.get("x-character-count")
        return TTSResult(
            audio_bytes=response.content,
            model=model_id,
            provider=self.name,
            voice_id=voice_id,
            output_format=output_format,
            characters=len(text),
            request_id=request_id,
            character_cost=int(cost_header) if cost_header and cost_header.isdigit() else None,
        )


    def _synthesize_with_timestamps(self, text: str, body: dict[str, Any], *, voice_id: str, model_id: str,
                                    output_format: str) -> TTSResult | None:
        """POST /with-timestamps: the same audio (same price) plus the start time of every character.
        Returns None when the endpoint rejects the request as unsupported, so the caller uses the plain endpoint;
        every other failure is raised exactly like the plain endpoint's."""
        cfg = self.settings.elevenlabs
        url = f"{cfg.base_url.rstrip('/')}/v1/text-to-speech/{voice_id}/with-timestamps"
        try:
            response = self._session.post(
                url, params={"output_format": output_format},
                headers={"xi-api-key": self._api_key, "Accept": "application/json", "Content-Type": "application/json"},
                json=body, timeout=(15, cfg.timeout_seconds))
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise TransientError(f"ElevenLabs connection problem: {type(exc).__name__}", provider=self.name) from exc
        request_id = response.headers.get("request-id") or response.headers.get("x-request-id")
        if response.status_code in (400, 404, 422) and "unsupported" in _error_detail(response).lower():
            return None
        if response.status_code != 200:
            retry_after = response.headers.get("retry-after")
            raise ProviderError(f"ElevenLabs TTS failed: {_error_detail(response)}", provider=self.name,
                                status_code=response.status_code, request_id=request_id,
                                retry_after=float(retry_after) if retry_after and retry_after.isdigit() else None)
        try:
            payload = response.json()
            audio = base64.b64decode(payload.get("audio_base64") or "")
        except (ValueError, TypeError) as exc:
            raise ProviderError("ElevenLabs returned an unreadable timestamps payload", provider=self.name,
                                retryable=True, request_id=request_id) from exc
        if not audio:
            raise ProviderError("ElevenLabs returned no audio payload", provider=self.name, retryable=True,
                                request_id=request_id)
        cost_header = response.headers.get("character-cost") or response.headers.get("x-character-count")
        return TTSResult(
            audio_bytes=audio, model=model_id, provider=self.name, voice_id=voice_id, output_format=output_format,
            characters=len(text), request_id=request_id,
            character_cost=int(cost_header) if cost_header and cost_header.isdigit() else None,
            char_starts=char_starts_for(text, payload.get("alignment")),
        )


def char_starts_for(text: str, alignment: dict[str, Any] | None) -> list[float] | None:
    """Start time of each character of `text`, or None when the alignment does not describe exactly this text
    (then callers fall back to proportional timing rather than trust a shifted map)."""
    if not alignment:
        return None
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    if len(chars) != len(starts) or "".join(chars) != text:
        return None
    return [round(float(s), 3) for s in starts]


class ElevenLabsTranscriptionProvider(TranscriptionProvider):
    """Speech-to-text (POST /v1/speech-to-text, Scribe) used to verify generated narration."""

    name = "elevenlabs"

    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        if not settings.secrets.elevenlabs_api_key:
            raise ProviderError(_NO_KEY, provider=self.name, retryable=False)
        self.settings = settings
        self._session = session or requests.Session()
        self._api_key = settings.secrets.elevenlabs_api_key.get_secret_value()

    def transcribe(self, audio_path: Path, *, model_id: str, language: str | None = None) -> dict[str, Any]:
        data = {"model_id": model_id, "tag_audio_events": "false", "timestamps_granularity": "none"}
        if language:
            data["language_code"] = language.split("-")[0].lower()
        url = f"{self.settings.elevenlabs.base_url.rstrip('/')}/v1/speech-to-text"
        try:
            with audio_path.open("rb") as handle:
                response = self._session.post(url, headers={"xi-api-key": self._api_key}, data=data,
                                              files={"file": (audio_path.name, handle, "audio/mpeg")},
                                              timeout=(15, self.settings.elevenlabs.timeout_seconds))
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise TransientError(f"ElevenLabs STT connection problem: {type(exc).__name__}", provider=self.name) from exc
        request_id = response.headers.get("request-id")
        if response.status_code != 200:
            raise ProviderError(f"ElevenLabs speech-to-text failed: {_error_detail(response)}", provider=self.name,
                                status_code=response.status_code, request_id=request_id)
        payload = response.json()
        return {"text": payload.get("text", ""), "language_code": payload.get("language_code"),
                "request_id": request_id}


class ElevenLabsMusicProvider(MusicProvider):
    """Eleven Music (POST /v1/music): a prompt-driven track of a fixed length."""

    name = "elevenlabs"

    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        if not settings.secrets.elevenlabs_api_key:
            raise ProviderError(_NO_KEY, provider=self.name, retryable=False)
        self.settings = settings
        self._session = session or requests.Session()
        self._api_key = settings.secrets.elevenlabs_api_key.get_secret_value()

    def compose(self, prompt: str, *, length_ms: int, model_id: str, force_instrumental: bool,
                output_format: str) -> MusicResult:
        body = {"prompt": prompt, "music_length_ms": length_ms, "model_id": model_id,
                "force_instrumental": force_instrumental}
        codec = output_format.split("_")[0]
        url = f"{self.settings.elevenlabs.base_url.rstrip('/')}/v1/music"
        try:
            response = self._session.post(
                url, params={"output_format": output_format},
                headers={"xi-api-key": self._api_key, "Accept": _ACCEPT.get(codec, "application/octet-stream"),
                         "Content-Type": "application/json"},
                json=body, timeout=(15, self.settings.music.generation.timeout_seconds))
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise TransientError(f"Eleven Music connection problem: {type(exc).__name__}", provider=self.name) from exc

        request_id = response.headers.get("request-id") or response.headers.get("x-request-id")
        if response.status_code != 200:
            retry_after = response.headers.get("retry-after")
            raise ProviderError(f"Eleven Music failed: {_error_detail(response)}", provider=self.name,
                                status_code=response.status_code, request_id=request_id,
                                retry_after=float(retry_after) if retry_after and retry_after.isdigit() else None)
        if "json" in response.headers.get("content-type", "") or not response.content:
            raise ProviderError("Eleven Music returned no audio payload", provider=self.name, retryable=True,
                                request_id=request_id)
        cost_header = response.headers.get("character-cost")
        return MusicResult(audio_bytes=response.content, model=model_id, provider=self.name,
                           output_format=output_format, length_ms=length_ms, request_id=request_id,
                           credit_cost=int(cost_header) if cost_header and cost_header.isdigit() else None)


def _error_detail(response: requests.Response) -> str:
    try:
        payload = response.json()
        detail = payload.get("detail", payload)
        if isinstance(detail, dict):
            return str(detail.get("message") or detail.get("status") or detail)
        return str(detail)[:300]
    except ValueError:
        return response.text[:300]
