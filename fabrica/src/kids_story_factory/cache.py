"""Content-addressed cache (section 41): never pay twice for an identical, still-valid generation.

cache/<kind>/<hash>.<ext>   e.g. cache/audio/<hash>.mp3, cache/image/<hash>.png, cache/text/<hash>.json
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kids_story_factory.utils import atomic_write_bytes, atomic_write_json, read_json


class HashCache:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, kind: str, key: str, ext: str) -> Path:
        return self.root / kind / f"{key}.{ext.lstrip('.')}"

    def has(self, kind: str, key: str, ext: str) -> bool:
        candidate = self.path(kind, key, ext)
        return candidate.exists() and candidate.stat().st_size > 0

    def get_bytes(self, kind: str, key: str, ext: str) -> bytes | None:
        return self.path(kind, key, ext).read_bytes() if self.has(kind, key, ext) else None

    def put_bytes(self, kind: str, key: str, ext: str, data: bytes) -> Path:
        return atomic_write_bytes(self.path(kind, key, ext), data)

    def get_json(self, kind: str, key: str) -> Any | None:
        if not self.has(kind, key, "json"):
            return None
        try:
            return read_json(self.path(kind, key, "json"))
        except ValueError:
            return None

    def put_json(self, kind: str, key: str, data: Any) -> Path:
        return atomic_write_json(self.path(kind, key, "json"), data)

    def invalidate(self, kind: str, key: str, ext: str) -> None:
        self.path(kind, key, ext).unlink(missing_ok=True)
