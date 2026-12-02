"""Build providers from configuration and cap concurrent requests per provider (section 52)."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.models import ImageResult, ModerationResult, MusicResult, TextResult, TTSResult
from kids_story_factory.pipeline.retry import RetryPolicy
from kids_story_factory.providers.base import (
    ImageProvider,
    InstagramProvider,
    ModerationProvider,
    MusicProvider,
    TextProvider,
    TranscriptionProvider,
    TTSProvider,
    YouTubeProvider,
)
from kids_story_factory.video.ffmpeg import FFmpegTools, resolve_tools


class _ThrottledText(TextProvider):
    def __init__(self, inner: TextProvider, limit: threading.BoundedSemaphore) -> None:
        self.inner, self.limit, self.name = inner, limit, inner.name

    @property
    def model(self) -> str:
        return self.inner.model

    def generate_json(self, **kwargs: Any) -> TextResult:
        with self.limit:
            return self.inner.generate_json(**kwargs)


class _ThrottledImage(ImageProvider):
    def __init__(self, inner: ImageProvider, limit: threading.BoundedSemaphore) -> None:
        self.inner, self.limit, self.name = inner, limit, inner.name

    @property
    def model(self) -> str:
        return self.inner.model

    def generate(self, prompt: str, **kwargs: Any) -> ImageResult:
        with self.limit:
            return self.inner.generate(prompt, **kwargs)

    def edit(self, prompt: str, **kwargs: Any) -> ImageResult:
        with self.limit:
            return self.inner.edit(prompt, **kwargs)


class _ThrottledTTS(TTSProvider):
    def __init__(self, inner: TTSProvider, limit: threading.BoundedSemaphore) -> None:
        self.inner, self.limit, self.name = inner, limit, inner.name

    def synthesize(self, text: str, **kwargs: Any) -> TTSResult:
        with self.limit:
            return self.inner.synthesize(text, **kwargs)


class _ThrottledMusic(MusicProvider):
    def __init__(self, inner: MusicProvider, limit: threading.BoundedSemaphore) -> None:
        self.inner, self.limit, self.name = inner, limit, inner.name

    def compose(self, prompt: str, **kwargs: Any) -> MusicResult:
        with self.limit:
            return self.inner.compose(prompt, **kwargs)


class _NoModeration(ModerationProvider):
    name = "none"

    def moderate(self, texts: list[str]) -> ModerationResult:
        return ModerationResult(flagged=False, provider="none")


@dataclass
class ProviderOverrides:
    """Inject specific providers (tests, dashboard)."""

    text: TextProvider | None = None
    image: ImageProvider | None = None
    tts: TTSProvider | None = None
    music: MusicProvider | None = None
    moderation: ModerationProvider | None = None
    youtube: YouTubeProvider | None = None
    transcription: TranscriptionProvider | None = None
    instagram: InstagramProvider | None = None
    staging: Any = None  # staging.Staging: where a file is hosted for Instagram to download


class ProviderRegistry:
    def __init__(self, settings: Settings, overrides: ProviderOverrides | None = None) -> None:
        self.settings = settings
        self.overrides = overrides or ProviderOverrides()
        c = settings.concurrency
        self._limits = {
            "text": threading.BoundedSemaphore(max(1, c.openai_text)),
            "image": threading.BoundedSemaphore(max(1, c.openai_image)),
            "tts": threading.BoundedSemaphore(max(1, c.elevenlabs)),
        }
        self._lock = threading.Lock()

    @cached_property
    def ffmpeg(self) -> FFmpegTools:
        return resolve_tools(self.settings.ffmpeg_path, self.settings.ffprobe_path)

    @property
    def retry_policy(self) -> RetryPolicy:
        p = self.settings.pipeline
        return RetryPolicy(p.max_retries, p.retry_base_seconds, p.retry_max_delay_seconds)

    @cached_property
    def text(self) -> TextProvider:
        if self.overrides.text:
            inner = self.overrides.text
        elif self.settings.providers.text == "mock":
            from kids_story_factory.providers.mock import MockTextProvider

            inner = MockTextProvider()
        else:
            from kids_story_factory.providers.openai_provider import OpenAITextProvider

            inner = OpenAITextProvider(self.settings)
        return _ThrottledText(inner, self._limits["text"])

    @cached_property
    def image(self) -> ImageProvider:
        if self.overrides.image:
            inner = self.overrides.image
        elif self.settings.providers.image == "mock":
            from kids_story_factory.providers.mock import MockImageProvider

            inner = MockImageProvider()
        else:
            from kids_story_factory.providers.openai_provider import OpenAIImageProvider

            inner = OpenAIImageProvider(self.settings)
        return _ThrottledImage(inner, self._limits["image"])

    @cached_property
    def tts(self) -> TTSProvider:
        if self.overrides.tts:
            inner = self.overrides.tts
        elif self.settings.providers.tts == "mock":
            from kids_story_factory.providers.mock import MockTTSProvider

            inner = MockTTSProvider(self.ffmpeg, self.settings.story.wpm_for(self.settings.story.default_language))
        else:
            from kids_story_factory.providers.elevenlabs_provider import ElevenLabsTTSProvider

            inner = ElevenLabsTTSProvider(self.settings)
        return _ThrottledTTS(inner, self._limits["tts"])

    @cached_property
    def music(self) -> MusicProvider | None:
        """None when tracks come only from the licensed library (providers.music == library)."""
        if self.overrides.music:
            inner = self.overrides.music
        elif self.settings.providers.music == "library":
            return None
        elif self.settings.providers.music == "mock":
            from kids_story_factory.providers.mock import MockMusicProvider

            inner = MockMusicProvider(self.ffmpeg)
        else:
            from kids_story_factory.providers.elevenlabs_provider import ElevenLabsMusicProvider

            inner = ElevenLabsMusicProvider(self.settings)
        # Same ElevenLabs account as the narration: share its concurrency cap
        return _ThrottledMusic(inner, self._limits["tts"])

    @cached_property
    def transcription(self) -> TranscriptionProvider | None:
        """None when narration transcription is unavailable (mock TTS has no real speech to transcribe)."""
        if self.overrides.transcription:
            return self.overrides.transcription
        if self.settings.providers.tts == "mock":
            return None
        from kids_story_factory.providers.elevenlabs_provider import ElevenLabsTranscriptionProvider

        return ElevenLabsTranscriptionProvider(self.settings)

    @cached_property
    def moderation(self) -> ModerationProvider:
        if self.overrides.moderation:
            return self.overrides.moderation
        kind = self.settings.providers.moderation
        if kind == "none":
            return _NoModeration()
        if kind == "mock":
            from kids_story_factory.providers.mock import MockModerationProvider

            return MockModerationProvider()
        from kids_story_factory.providers.openai_provider import OpenAIModerationProvider

        return OpenAIModerationProvider(self.settings)

    @cached_property
    def youtube(self) -> YouTubeProvider:
        if self.overrides.youtube:
            return self.overrides.youtube
        if self.settings.providers.youtube == "mock":
            from kids_story_factory.providers.mock import MockYouTubeProvider

            state = self.settings.path(self.settings.paths.cache) / "mock_youtube_channel.json"
            return MockYouTubeProvider(Path(state))
        from kids_story_factory.providers.youtube_provider import YouTubeDataAPIProvider
        from kids_story_factory.youtube.auth import load_credentials

        return YouTubeDataAPIProvider(load_credentials(self.settings, interactive=False), self.retry_policy)

    @cached_property
    def staging(self):  # type: ignore[no-untyped-def]  # staging.Staging | None
        """Temporary hosting for Instagram's `video_url` flow; None = files go by direct upload."""
        if self.overrides.staging is not None:
            return self.overrides.staging
        from kids_story_factory.staging import build_staging

        return build_staging(self.settings)

    @cached_property
    def instagram(self) -> InstagramProvider:
        if self.overrides.instagram:
            return self.overrides.instagram
        if self.settings.providers.instagram == "mock":
            from kids_story_factory.providers.mock import MockInstagramProvider

            state = self.settings.path(self.settings.paths.cache) / "mock_instagram_profile.json"
            return MockInstagramProvider(Path(state), username=self.settings.instagram.username or "seu_perfil")
        from kids_story_factory.instagram_auth import load_token
        from kids_story_factory.pipeline.retry import ProviderError
        from kids_story_factory.providers.instagram_provider import InstagramGraphProvider

        token = load_token(self.settings)
        if token is None:
            raise ProviderError("Instagram não conectado: abra 'Conexões e ajuda' e conecte o perfil",
                                provider="instagram", retryable=False)
        return InstagramGraphProvider(self.settings.instagram, token.access_token, token.ig_user_id)
