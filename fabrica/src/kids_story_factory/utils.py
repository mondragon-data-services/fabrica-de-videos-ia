"""Small shared helpers: hashing, atomic file IO, time and text utilities."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_now_iso() -> str:
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(data: Any) -> str:
    """Stable JSON serialization used for hashing (sorted keys, no whitespace)."""
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(data: Any) -> str:
    return sha256_text(canonical_json(data))


def sha256_parts(*parts: Any) -> str:
    """Hash of several logical inputs; each part is canonicalised and length-delimited."""
    digest = hashlib.sha256()
    for part in parts:
        encoded = (part if isinstance(part, str) else canonical_json(part)).encode("utf-8")
        digest.update(str(len(encoded)).encode("ascii") + b":" + encoded + b"|")
    return digest.hexdigest()


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    """Write via a temp file + rename so a crash never leaves a half-written artifact."""
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path


def atomic_write_text(path: Path, text: str) -> Path:
    return atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, data: Any) -> Path:
    return atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def slugify(text: str, max_length: int = 60) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", strip_accents(text).lower()).strip("-")
    return slug[:max_length].strip("-") or "item"


_WORD_RE = re.compile(r"\b\w+\b", re.UNICODE)


def count_words(text: str) -> int:
    return len(_WORD_RE.findall(text or ""))


def tokenize(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(strip_accents(text or ""))]


def safe_story_dirname(story_id: str) -> str:
    """Story ids come from a spreadsheet; keep them filesystem safe and stable."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(story_id)).strip("._")
    if not cleaned:
        raise ValueError(f"story_id {story_id!r} cannot be used as a directory name")
    return cleaned
