"""OpenAI and ElevenLabs providers against fake transports (no network, no cost)."""

import base64
import json
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from kids_story_factory.config import Secrets
from kids_story_factory.pipeline.retry import ProviderError, TransientError
from kids_story_factory.providers.elevenlabs_provider import ElevenLabsMusicProvider, ElevenLabsTTSProvider
from kids_story_factory.providers.openai_provider import OpenAIImageProvider, OpenAITextProvider
from tests.conftest import make_settings


class FakeResponse:
    def __init__(self, status: int, content: bytes = b"", headers: dict | None = None, payload: dict | None = None):
        self.status_code = status
        self.content = content
        self.headers = headers or {}
        self._payload = payload
        self.text = json.dumps(payload) if payload else content.decode("latin-1")

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def post(self, url, **kwargs):
        self.requests.append({"url": url, **kwargs})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _settings(project, **secrets):
    settings = make_settings(project)
    return settings.model_copy(update={"secrets": Secrets(**secrets)})


def test_elevenlabs_success_request_shape(project):
    settings = _settings(project, elevenlabs_api_key=SecretStr("sk_test_key_123456"))
    session = FakeSession([FakeResponse(200, b"ID3audio", {"content-type": "audio/mpeg", "request-id": "req-1",
                                                           "character-cost": "11"})])
    provider = ElevenLabsTTSProvider(settings, session=session)
    result = provider.synthesize("Era uma vez", voice_id="voice1", model_id="eleven_multilingual_v2",
                                 voice_settings={"stability": 0.6}, output_format="mp3_44100_128", language="pt-BR",
                                 previous_text="Antes.", next_text="Depois.")
    assert result.audio_bytes == b"ID3audio" and result.request_id == "req-1" and result.character_cost == 11
    request = session.requests[0]
    assert request["url"].endswith("/v1/text-to-speech/voice1")
    assert request["params"] == {"output_format": "mp3_44100_128"}
    assert request["headers"]["xi-api-key"] == "sk_test_key_123456"
    assert request["json"]["previous_text"] == "Antes." and request["json"]["next_text"] == "Depois."
    assert "language_code" not in request["json"]  # not supported by eleven_multilingual_v2
    assert request["timeout"][1] == settings.elevenlabs.timeout_seconds


def test_elevenlabs_language_code_for_supported_models(project):
    settings = _settings(project, elevenlabs_api_key=SecretStr("k" * 20))
    session = FakeSession([FakeResponse(200, b"ID3", {"content-type": "audio/mpeg"})])
    ElevenLabsTTSProvider(settings, session=session).synthesize(
        "Hi", voice_id="v", model_id="eleven_v3", voice_settings={}, output_format="mp3_44100_128", language="pt-BR")
    assert session.requests[0]["json"]["language_code"] == "pt"


def test_eleven_v3_never_sends_request_stitching(project):
    settings = _settings(project, elevenlabs_api_key=SecretStr("k" * 20))
    session = FakeSession([FakeResponse(200, b"ID3", {"content-type": "audio/mpeg"})])
    ElevenLabsTTSProvider(settings, session=session).synthesize(
        "Oi", voice_id="v", model_id="eleven_v3", voice_settings={}, output_format="mp3_44100_128",
        previous_text="Antes.", next_text="Depois.")
    body = session.requests[0]["json"]
    assert "previous_text" not in body and "next_text" not in body
    assert settings.elevenlabs.supports_stitching("eleven_multilingual_v2")


@pytest.mark.parametrize("status,retryable", [(429, True), (503, True), (401, False), (422, False)])
def test_elevenlabs_error_classification(project, status, retryable):
    settings = _settings(project, elevenlabs_api_key=SecretStr("k" * 20))
    session = FakeSession([FakeResponse(status, headers={"retry-after": "7"},
                                        payload={"detail": {"message": "nope", "status": "x"}})])
    with pytest.raises(ProviderError) as info:
        ElevenLabsTTSProvider(settings, session=session).synthesize(
            "Hi", voice_id="v", model_id="m", voice_settings={}, output_format="mp3_44100_128")
    assert info.value.retryable is retryable and info.value.status_code == status
    assert info.value.retry_after == 7.0
    assert "k" * 20 not in str(info.value)


def test_elevenlabs_timeout_is_transient(project):
    import requests

    settings = _settings(project, elevenlabs_api_key=SecretStr("k" * 20))
    session = FakeSession([requests.Timeout("slow")])
    with pytest.raises(TransientError):
        ElevenLabsTTSProvider(settings, session=session).synthesize(
            "Hi", voice_id="v", model_id="m", voice_settings={}, output_format="mp3_44100_128")


def test_elevenlabs_requires_key(project):
    with pytest.raises(ProviderError, match="ELEVENLABS_API_KEY"):
        ElevenLabsTTSProvider(_settings(project))


def test_eleven_music_request_shape_and_credit_cost(project):
    settings = _settings(project, elevenlabs_api_key=SecretStr("k" * 20))
    session = FakeSession([FakeResponse(200, b"ID3song", {"content-type": "audio/mpeg", "request-id": "req-m",
                                                          "character-cost": "1350"})])
    result = ElevenLabsMusicProvider(settings, session=session).compose(
        "happy ukulele", length_ms=90000, model_id="music_v1", force_instrumental=True, output_format="mp3_44100_128")
    assert result.audio_bytes == b"ID3song" and result.credit_cost == 1350 and result.request_id == "req-m"
    request = session.requests[0]
    assert request["url"].endswith("/v1/music") and request["params"] == {"output_format": "mp3_44100_128"}
    assert request["json"] == {"prompt": "happy ukulele", "music_length_ms": 90000, "model_id": "music_v1",
                               "force_instrumental": True}
    assert request["headers"]["Accept"] == "audio/mpeg"
    assert request["timeout"][1] == settings.music.generation.timeout_seconds


@pytest.mark.parametrize("status,retryable", [(429, True), (401, False), (422, False)])
def test_eleven_music_errors(project, status, retryable):
    settings = _settings(project, elevenlabs_api_key=SecretStr("k" * 20))
    session = FakeSession([FakeResponse(status, payload={"detail": {"message": "missing_permissions"}})])
    with pytest.raises(ProviderError) as info:
        ElevenLabsMusicProvider(settings, session=session).compose(
            "calm", length_ms=30000, model_id="music_v1", force_instrumental=True, output_format="mp3_44100_128")
    assert info.value.retryable is retryable and "missing_permissions" in str(info.value)


class FakeOpenAI:
    def __init__(self, text=None, image=None):
        self.calls = []
        outer = self

        class Responses:
            def create(self, **kwargs):
                outer.calls.append(("responses", kwargs))
                return SimpleNamespace(output_text=text, status="completed", model=kwargs["model"],
                                       usage=SimpleNamespace(input_tokens=100, output_tokens=50), _request_id="r1")

        class Images:
            def generate(self, **kwargs):
                outer.calls.append(("generate", kwargs))
                usage = SimpleNamespace(input_tokens=120, output_tokens=4000,
                                        input_tokens_details=SimpleNamespace(text_tokens=120, image_tokens=0))
                return SimpleNamespace(data=[SimpleNamespace(b64_json=image, revised_prompt=None)], _request_id="i1",
                                       usage=usage)

            def edit(self, **kwargs):
                outer.calls.append(("edit", kwargs))
                return SimpleNamespace(data=[SimpleNamespace(b64_json=image)], _request_id="e1")

        self.responses = Responses()
        self.images = Images()


def test_openai_text_uses_strict_json_schema(project):
    settings = _settings(project, openai_api_key=SecretStr("sk-test-0123456789abcdef"))
    provider = OpenAITextProvider(settings)
    provider._client = FakeOpenAI(text=json.dumps({"safe": True, "score": 1, "issues": []}))
    schema = {"type": "object", "properties": {"safe": {"type": "boolean"}, "name": {"type": "string", "minLength": 2}}}
    result = provider.generate_json(system="sys", user="usr", schema=schema, schema_name="safety_review")
    assert result.data["safe"] is True and result.input_tokens == 100 and result.request_id == "r1"
    kwargs = provider._client.calls[0][1]
    assert kwargs["model"] == settings.openai.text_model
    fmt = kwargs["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True
    assert fmt["schema"]["additionalProperties"] is False and "minLength" not in json.dumps(fmt["schema"])


def test_openai_text_invalid_json_is_retryable(project):
    settings = _settings(project, openai_api_key=SecretStr("sk-test-0123456789abcdef"))
    provider = OpenAITextProvider(settings)
    provider._client = FakeOpenAI(text="{not json")
    with pytest.raises(ProviderError) as info:
        provider.generate_json(system="s", user="u", schema={"type": "object"}, schema_name="x")
    assert info.value.retryable


def test_openai_images_generate_and_edit_use_configured_models(project):
    settings = _settings(project, openai_api_key=SecretStr("sk-test-0123456789abcdef"))
    provider = OpenAIImageProvider(settings)
    provider._client = FakeOpenAI(image=base64.b64encode(b"PNGDATA").decode())
    generated = provider.generate("a rabbit", size="1920x1088", quality="high")
    assert generated.image_bytes == b"PNGDATA"
    assert (generated.text_input_tokens, generated.image_input_tokens, generated.output_tokens) == (120, 0, 4000)
    from kids_story_factory.database import Database
    from kids_story_factory.pipeline.budget import CostTracker

    tracker = CostTracker(settings, Database(project / "c.sqlite"))
    expected = (120 * settings.pricing.openai_image_text_input_per_1m_tokens
                + 4000 * settings.pricing.openai_image_output_per_1m_tokens) / 1e6
    assert tracker.image_usage_cost(120, 0, 4000) == pytest.approx(expected)
    assert tracker.image_usage_cost(None, None, None) is None
    edited = provider.edit("scene", reference_images=[b"ref1", b"ref2"], size="1920x1088", quality="high")
    assert edited.model == settings.openai.image_edit_model
    kind, generate_kwargs = provider._client.calls[0]
    assert generate_kwargs["model"] == settings.openai.image_model and generate_kwargs["size"] == "1920x1088"
    kind, edit_kwargs = provider._client.calls[1]
    assert kind == "edit" and len(edit_kwargs["image"]) == 2 and edit_kwargs["image"][0].name == "reference_1.png"
