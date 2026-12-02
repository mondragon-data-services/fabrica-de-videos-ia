"""Shared Google OAuth 2.0 (installed app) used by YouTube and Google Sheets.

Each integration keeps its own token file and scopes, so the channel account and the spreadsheet
owner can be different Google accounts. Tokens live in secrets/ (git-ignored) and are never logged.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger, register_secrets
from kids_story_factory.utils import atomic_write_text

logger = get_logger(__name__)


class GoogleAuthError(RuntimeError):
    pass


def client_config(settings: Settings) -> dict[str, Any]:
    secrets = settings.secrets
    if secrets.youtube_client_id and secrets.youtube_client_secret:
        return {"installed": {
            "client_id": secrets.youtube_client_id.get_secret_value(),
            "client_secret": secrets.youtube_client_secret.get_secret_value(),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }}
    path = settings.path(settings.youtube.client_secrets_file)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    raise GoogleAuthError("no Google OAuth client configured: set YOUTUBE_CLIENT_ID/YOUTUBE_CLIENT_SECRET in .env "
                          f"or place the 'Desktop app' client JSON at {settings.youtube.client_secrets_file}")


def save_token(path: Path, credentials: Any) -> None:
    atomic_write_text(path, credentials.to_json())
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - best effort on Windows
        pass


def load_google_credentials(settings: Settings, *, token_path: Path, scopes: list[str], interactive: bool,
                            auth_command: str) -> Any:
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    credentials = None
    if token_path.exists():
        credentials = Credentials.from_authorized_user_file(str(token_path), scopes)
        granted = set(json.loads(token_path.read_text(encoding="utf-8")).get("scopes") or [])
        missing = sorted(set(scopes) - granted) if granted else []
        if missing:
            logger.warning("stored Google token %s lacks scopes %s; re-authorization required", token_path.name, missing)
            credentials = None
    if credentials and credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
            save_token(token_path, credentials)
        except RefreshError as exc:
            logger.warning("Google token refresh failed (%s); re-authorization required", type(exc).__name__)
            credentials = None
    if credentials and credentials.valid:
        register_secrets([v for v in (credentials.token, credentials.refresh_token) if v])
        return credentials
    if not interactive:
        raise GoogleAuthError(f"Google authorization missing or expired. Run: python -m kids_story_factory {auth_command}")

    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_config(client_config(settings), scopes=scopes)
    credentials = flow.run_local_server(port=0, open_browser=True, prompt="consent", access_type="offline")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    save_token(token_path, credentials)
    register_secrets([v for v in (credentials.token, credentials.refresh_token) if v])
    logger.info("Google authorization stored at %s", token_path)
    return credentials
