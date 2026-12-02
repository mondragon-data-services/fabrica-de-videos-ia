"""OpenAI implementations: structured text (Responses API), images and moderation.

The SDK's own retries are disabled (max_retries=0): retries are handled by
pipeline.retry so every attempt is logged and bounded by our policy.
"""

from __future__ import annotations

import base64
import copy
import json
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.models import ImageResult, ModerationResult, TextResult
from kids_story_factory.pipeline.retry import ProviderError, TransientError
from kids_story_factory.providers.base import ImageProvider, ModerationProvider, TextProvider

# Keywords not accepted by strict structured outputs; validated locally with jsonschema instead.
_STRICT_UNSUPPORTED = {"minLength", "maxLength", "default", "examples"}


def to_strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    def clean(node: Any) -> Any:
        if isinstance(node, dict):
            result = {k: clean(v) for k, v in node.items() if k not in _STRICT_UNSUPPORTED}
            if result.get("type") == "object":
                result["additionalProperties"] = False
                result["required"] = list(result.get("properties", {}).keys())
            return result
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node

    return clean(copy.deepcopy(schema))


def _client(settings: Settings) -> Any:
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ProviderError("openai package is not installed", provider="openai", retryable=False) from exc
    if not settings.secrets.openai_api_key:
        raise ProviderError("OPENAI_API_KEY is not configured", provider="openai", retryable=False)
    return OpenAI(
        api_key=settings.secrets.openai_api_key.get_secret_value(),
        organization=settings.secrets.openai_org_id,
        project=settings.secrets.openai_project_id,
        timeout=settings.openai.timeout_seconds,
        max_retries=0,
    )


def _image_usage(response: Any) -> dict[str, int | None]:
    """Token usage of gpt-image responses: text/image input tokens and output tokens."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    details = getattr(usage, "input_tokens_details", None)
    text_tokens = getattr(details, "text_tokens", None)
    image_tokens = getattr(details, "image_tokens", None)
    input_tokens = getattr(usage, "input_tokens", None)
    if text_tokens is None and image_tokens is None and input_tokens is not None:
        text_tokens = input_tokens
    return {"text_input_tokens": text_tokens, "image_input_tokens": image_tokens,
            "output_tokens": getattr(usage, "output_tokens", None)}


def _translate_error(exc: Exception) -> ProviderError:
    import openai

    request_id = getattr(exc, "request_id", None)
    if isinstance(exc, openai.APITimeoutError | openai.APIConnectionError):
        return TransientError(f"OpenAI connection problem: {type(exc).__name__}", provider="openai")
    if isinstance(exc, openai.APIStatusError):
        retry_after = None
        try:
            header = exc.response.headers.get("retry-after")
            retry_after = float(header) if header else None
        except (AttributeError, ValueError):
            pass
        message = getattr(exc, "message", None) or str(exc)
        return ProviderError(f"OpenAI API error: {message}", provider="openai", status_code=exc.status_code,
                             request_id=request_id, retry_after=retry_after)
    return ProviderError(f"OpenAI unexpected error: {exc}", provider="openai", retryable=False)


class OpenAITextProvider(TextProvider):
    name = "openai"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = _client(settings)

    @property
    def model(self) -> str:
        return self.settings.openai.text_model

    def generate_json(self, *, system: str, user: str, schema: dict[str, Any], schema_name: str,
                      variables: dict[str, Any] | None = None, images: list[bytes] | None = None) -> TextResult:
        import openai

        user_content: Any = user
        if images:
            user_content = [{"type": "input_text", "text": user}]
            for data in images:
                mime = "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"
                user_content.append({"type": "input_image", "detail": "high",
                                     "image_url": f"data:{mime};base64,{base64.b64encode(data).decode()}"})
        try:
            response = self._client.responses.create(
                model=self.model,
                input=[{"role": "system", "content": system}, {"role": "user", "content": user_content}],
                text={"format": {"type": "json_schema", "name": schema_name, "schema": to_strict_schema(schema),
                                 "strict": True}},
                max_output_tokens=self.settings.openai.max_output_tokens,
            )
        except openai.OpenAIError as exc:
            raise _translate_error(exc) from exc

        request_id = getattr(response, "_request_id", None)
        status = getattr(response, "status", "completed")
        if status == "incomplete":
            reason = getattr(getattr(response, "incomplete_details", None), "reason", "unknown")
            raise ProviderError(f"OpenAI response incomplete ({reason})", provider="openai", retryable=True,
                                request_id=request_id)
        text = getattr(response, "output_text", "") or ""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError("OpenAI returned invalid JSON", provider="openai", retryable=True,
                                request_id=request_id) from exc
        usage = getattr(response, "usage", None)
        return TextResult(
            data=data,
            model=getattr(response, "model", self.model) or self.model,
            provider=self.name,
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            request_id=request_id,
        )


class OpenAIImageProvider(ImageProvider):
    name = "openai"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = _client(settings)

    @property
    def model(self) -> str:
        return self.settings.openai.image_model

    def generate(self, prompt: str, *, size: str = "1536x1024", quality: str = "medium") -> ImageResult:
        import openai

        try:
            response = self._client.images.generate(
                model=self.model,
                prompt=prompt,
                size=size,
                quality=quality,
                output_format=self.settings.openai.image_output_format,
                n=1,
            )
        except openai.OpenAIError as exc:
            raise _translate_error(exc) from exc
        request_id = getattr(response, "_request_id", None)
        if not response.data or not response.data[0].b64_json:
            raise ProviderError("OpenAI image response has no image data", provider="openai", retryable=True,
                                request_id=request_id)
        return ImageResult(
            image_bytes=base64.b64decode(response.data[0].b64_json),
            model=self.model,
            provider=self.name,
            size=size,
            quality=quality,
            request_id=request_id,
            revised_prompt=getattr(response.data[0], "revised_prompt", None),
            **_image_usage(response),
        )


    def edit(self, prompt: str, *, reference_images: list[bytes], size: str = "1536x1024",
             quality: str = "medium") -> ImageResult:
        import io

        import openai

        model = self.settings.openai.edit_model
        files = []
        for index, data in enumerate(reference_images):
            handle = io.BytesIO(data)
            handle.name = f"reference_{index + 1}.png"
            files.append(handle)
        try:
            response = self._client.images.edit(
                model=model,
                image=files,
                prompt=prompt,
                size=size,
                quality=quality,
                output_format=self.settings.openai.image_output_format,
                n=1,
            )
        except openai.OpenAIError as exc:
            raise _translate_error(exc) from exc
        request_id = getattr(response, "_request_id", None)
        if not response.data or not response.data[0].b64_json:
            raise ProviderError("OpenAI image edit response has no image data", provider="openai", retryable=True,
                                request_id=request_id)
        return ImageResult(image_bytes=base64.b64decode(response.data[0].b64_json), model=model, provider=self.name,
                           size=size, quality=quality, request_id=request_id, **_image_usage(response))


class OpenAIModerationProvider(ModerationProvider):
    name = "openai"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = _client(settings)

    def moderate(self, texts: list[str]) -> ModerationResult:
        import openai

        try:
            response = self._client.moderations.create(model=self.settings.openai.moderation_model, input=texts)
        except openai.OpenAIError as exc:
            raise _translate_error(exc) from exc
        flagged = False
        categories: dict[str, bool] = {}
        scores: dict[str, float] = {}
        for result in response.results:
            flagged = flagged or bool(result.flagged)
            for key, value in (result.categories.model_dump() if result.categories else {}).items():
                categories[key] = categories.get(key, False) or bool(value)
            for key, value in (result.category_scores.model_dump() if result.category_scores else {}).items():
                scores[key] = max(scores.get(key, 0.0), float(value or 0.0))
        return ModerationResult(flagged=flagged, categories=categories, scores=scores, provider=self.name,
                                model=self.settings.openai.moderation_model)
