"""Structured JSON logging with secret redaction.

logs/pipeline.log  -> every event (JSON lines)
logs/errors.log    -> ERROR and above (JSON lines)
console            -> short human-readable lines
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

# Extra fields promoted to top-level JSON keys when present on a record.
STRUCTURED_FIELDS = (
    "story_id",
    "stage",
    "status",
    "duration_ms",
    "model",
    "provider",
    "prompt_version",
    "input_hash",
    "request_id",
    "cost_usd",
    "path",
    "attempt",
    "http_status",
    "youtube_video_id",
    "scene_number",
    "error_code",
    "details",
)

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),  # OpenAI style keys
    re.compile(r"(?i)(xi-api-key|authorization|api[_-]?key|client_secret|refresh_token|access_token)"
               r"([\"'\s:=]+)(Bearer\s+)?[A-Za-z0-9_\-\.~+/]{8,}=*"),
    re.compile(r"ya29\.[A-Za-z0-9_\-\.]+"),  # Google OAuth access tokens
    re.compile(r"1//[A-Za-z0-9_\-]{20,}"),  # Google refresh tokens
    re.compile(r"GOCSPX-[A-Za-z0-9_\-]+"),  # Google client secrets
]

_known_secrets: set[str] = set()
_lock = threading.Lock()
REDACTED = "***REDACTED***"


def register_secrets(values: list[str]) -> None:
    """Exact secret values (from env) that must never reach any log sink."""
    with _lock:
        _known_secrets.update(v for v in values if v and len(v) >= 6)


def redact(text: str) -> str:
    if not text:
        return text
    for secret in _known_secrets:
        if secret in text:
            text = text.replace(secret, REDACTED)
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 2:
            text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
        else:
            text = pattern.sub(REDACTED, text)
    return text


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: (REDACTED if _is_secret_key(k) else _redact_value(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_value(v) for v in value]
    return value


def _is_secret_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(token in lowered for token in ("api_key", "apikey", "secret", "token", "password", "authorization"))


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.args:
            record.args = tuple(_redact_value(a) for a in record.args) if isinstance(record.args, tuple) else record.args
        for field in STRUCTURED_FIELDS:
            if hasattr(record, field):
                setattr(record, field, _redact_value(getattr(record, field)))
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in STRUCTURED_FIELDS:
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return redact(json.dumps(payload, ensure_ascii=False, default=str))


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        prefix = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        parts = [prefix, f"{record.levelname:<7}"]
        story = getattr(record, "story_id", None)
        stage = getattr(record, "stage", None)
        if story:
            parts.append(f"[{story}]")
        if stage:
            parts.append(f"{stage}:")
        parts.append(record.getMessage())
        if record.exc_info and record.levelno >= logging.ERROR:
            parts.append("| " + self.formatException(record.exc_info).splitlines()[-1])
        return redact(" ".join(parts))


_configured = False


def setup_logging(logs_dir: Path, level: str = "INFO", max_bytes: int = 10_000_000, backup_count: int = 5,
                  console: bool = True) -> None:
    global _configured
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("kids_story_factory")
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level.upper())
    root.propagate = False
    redactor = RedactingFilter()

    pipeline_handler = RotatingFileHandler(logs_dir / "pipeline.log", maxBytes=max_bytes,
                                           backupCount=backup_count, encoding="utf-8")
    pipeline_handler.setFormatter(JsonFormatter())
    pipeline_handler.addFilter(redactor)
    root.addHandler(pipeline_handler)

    error_handler = RotatingFileHandler(logs_dir / "errors.log", maxBytes=max_bytes,
                                        backupCount=backup_count, encoding="utf-8")
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(JsonFormatter())
    error_handler.addFilter(redactor)
    root.addHandler(error_handler)

    if console:
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setFormatter(ConsoleFormatter())
        console_handler.addFilter(redactor)
        root.addHandler(console_handler)

    # Third-party HTTP libraries can log headers at DEBUG — keep them quiet.
    for noisy in ("httpx", "httpcore", "urllib3", "openai", "googleapiclient", "google_auth_oauthlib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    if not name.startswith("kids_story_factory"):
        name = f"kids_story_factory.{name}"
    return logging.getLogger(name)


def log_event(logger: logging.Logger, message: str, level: int = logging.INFO, **fields: Any) -> None:
    logger.log(level, message, extra={k: v for k, v in fields.items() if v is not None})
