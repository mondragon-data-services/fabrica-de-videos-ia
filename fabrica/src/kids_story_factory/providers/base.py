"""Provider interfaces (sections 43/44). The pipeline depends only on these abstractions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kids_story_factory.models import (
    ImageResult,
    ModerationResult,
    MusicResult,
    ProcessingStatus,
    TextResult,
    TTSResult,
    UploadResult,
)


class TextProvider(ABC):
    name: str = "text"

    @abstractmethod
    def generate_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        variables: dict[str, Any] | None = None,
        images: list[bytes] | None = None,
    ) -> TextResult:
        """Return JSON conforming to `schema`. `variables` are the template inputs (tracing / mocks);
        `images` (PNG/JPEG bytes) are attached for vision checks."""

    @property
    @abstractmethod
    def model(self) -> str: ...


class ImageProvider(ABC):
    name: str = "image"

    @abstractmethod
    def generate(self, prompt: str, *, size: str = "1536x1024", quality: str = "medium") -> ImageResult: ...

    @abstractmethod
    def edit(self, prompt: str, *, reference_images: list[bytes], size: str = "1536x1024",
             quality: str = "medium") -> ImageResult:
        """Generate an image guided by reference images (character sheets) for visual consistency."""

    @property
    @abstractmethod
    def model(self) -> str: ...


class TTSProvider(ABC):
    name: str = "tts"

    @abstractmethod
    def synthesize(
        self,
        text: str,
        *,
        voice_id: str,
        model_id: str,
        voice_settings: dict[str, Any],
        output_format: str,
        language: str | None = None,
        previous_text: str | None = None,
        next_text: str | None = None,
    ) -> TTSResult: ...


class MusicProvider(ABC):
    name: str = "music"

    @abstractmethod
    def compose(self, prompt: str, *, length_ms: int, model_id: str, force_instrumental: bool,
                output_format: str) -> MusicResult: ...


class TranscriptionProvider(ABC):
    name: str = "transcription"

    @abstractmethod
    def transcribe(self, audio_path: Path, *, model_id: str, language: str | None = None) -> dict[str, Any]:
        """Return {"text", "language_code", "request_id"} for the spoken audio."""


class ModerationProvider(ABC):
    name: str = "moderation"

    @abstractmethod
    def moderate(self, texts: list[str]) -> ModerationResult: ...


class YouTubeProvider(ABC):
    name: str = "youtube"

    @abstractmethod
    def upload_video(
        self,
        video_path: Path,
        body: dict[str, Any],
        *,
        chunk_size_bytes: int,
        progress: Callable[[float], None] | None = None,
    ) -> UploadResult: ...

    @abstractmethod
    def get_processing_status(self, video_id: str) -> ProcessingStatus: ...

    @abstractmethod
    def set_thumbnail(self, video_id: str, image_path: Path) -> None: ...

    @abstractmethod
    def add_to_playlist(self, video_id: str, playlist_id: str) -> None: ...

    @abstractmethod
    def set_privacy(self, video_id: str, privacy_status: str) -> str:
        """Change only the privacy of an existing video (other status fields preserved). Returns the new privacy."""

    @abstractmethod
    def find_video_by_marker(self, marker: str, max_results: int = 50) -> str | None:
        """Look for an already-uploaded video carrying our idempotency marker (crash recovery)."""

    def upload_captions(self, video_id: str, caption_path: Path, language: str, name: str) -> None:
        """Attach a subtitle file (SRT) to a video as a published caption track."""
        raise NotImplementedError(f"{self.name} cannot upload captions")


class InstagramProvider(ABC):
    """Reels of one professional Instagram account. Publishing is a container that receives the file, is processed
    by Instagram and only becomes a post when `publish` is called — the single call that must never repeat."""

    name: str = "instagram"

    @abstractmethod
    def account(self) -> dict[str, Any]:
        """{"id", "username"} of the connected profile (a free read that proves the token still works)."""

    @abstractmethod
    def publishing_quota(self) -> dict[str, int]:
        """{"used", "total"}: posts published through the API in the rolling 24 hours."""

    @abstractmethod
    def create_reel_container(self, *, caption: str, share_to_feed: bool, thumb_offset_ms: int,
                              video_url: str | None = None) -> str:
        """Open a Reel container and return its id. With `video_url` Instagram downloads the file itself and
        processes it in the background; without it the container waits for `upload_video`."""

    @abstractmethod
    def upload_video(self, container_id: str, video_path: Path, *,
                     progress: Callable[[float], None] | None = None) -> None: ...

    @abstractmethod
    def container_status(self, container_id: str) -> tuple[str, str]:
        """(status_code, detail): IN_PROGRESS | FINISHED | PUBLISHED | ERROR | EXPIRED."""

    @abstractmethod
    def publish(self, container_id: str) -> str:
        """Turn a FINISHED container into a post. Returns the media id."""

    @abstractmethod
    def media_info(self, media_id: str) -> dict[str, Any]:
        """{"id", "permalink", "caption", "timestamp"} of a published post."""

    @abstractmethod
    def recent_media(self, limit: int = 10) -> list[dict[str, Any]]:
        """The profile's latest posts, newest first (crash recovery: find a post whose id was not saved)."""
