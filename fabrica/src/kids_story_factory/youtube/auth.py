"""YouTube OAuth 2.0 (installed app). Tokens live in secrets/ (git-ignored) and are never logged."""

from __future__ import annotations

from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.google_auth import GoogleAuthError, client_config, load_google_credentials, save_token

YouTubeAuthError = GoogleAuthError
__all__ = ["YouTubeAuthError", "client_config", "load_credentials", "save_token"]


def load_credentials(settings: Settings, *, interactive: bool = False) -> Any:
    return load_google_credentials(settings, token_path=settings.path(settings.youtube.token_path),
                                   scopes=settings.youtube.scopes, interactive=interactive,
                                   auth_command="youtube-auth")
