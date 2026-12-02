"""SQLite persistence (V1). Thread-safe via a single connection guarded by a lock.

The manifest JSON is the production source of truth; the database is the
queryable index (status, costs, uploads, quality history, originality index).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from kids_story_factory.utils import utc_now_iso

# 2: content_type on stories and originality_index (documentaries)
SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT NOT NULL UNIQUE,
    title TEXT,
    status TEXT NOT NULL,
    error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    script_path TEXT,
    manifest_path TEXT,
    audio_path TEXT,
    thumbnail_path TEXT,
    video_path TEXT,
    youtube_video_id TEXT,
    youtube_url TEXT,
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    estimated_cost REAL NOT NULL DEFAULT 0,
    input_hash TEXT,
    content_type TEXT NOT NULL DEFAULT 'KIDS'
);
CREATE INDEX IF NOT EXISTS idx_stories_status ON stories(status);

CREATE TABLE IF NOT EXISTS scenes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT NOT NULL,
    scene_number INTEGER NOT NULL,
    narration TEXT,
    duration REAL,
    image_path TEXT,
    audio_path TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    UNIQUE(story_id, scene_number)
);

CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT NOT NULL,
    type TEXT NOT NULL,
    path TEXT NOT NULL,
    hash TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    prompt_version TEXT,
    pipeline_version TEXT,
    input_hash TEXT,
    request_id TEXT,
    cached INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER,
    metadata TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_story ON assets(story_id, type);
CREATE INDEX IF NOT EXISTS idx_assets_hash ON assets(hash);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER,
    error TEXT,
    details TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_story ON pipeline_runs(story_id);

CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT,
    batch_id TEXT,
    stage TEXT,
    provider TEXT NOT NULL,
    model TEXT,
    units REAL,
    unit_type TEXT,
    cost_usd REAL NOT NULL DEFAULT 0,
    estimated INTEGER NOT NULL DEFAULT 1,
    request_id TEXT,
    cached INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_story ON api_usage(story_id);
CREATE INDEX IF NOT EXISTS idx_usage_batch ON api_usage(batch_id);

CREATE TABLE IF NOT EXISTS youtube_uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT NOT NULL UNIQUE,
    marker TEXT NOT NULL,
    video_id TEXT,
    url TEXT,
    state TEXT NOT NULL,
    privacy_status TEXT,
    upload_status TEXT,
    processing_status TEXT,
    failure_reason TEXT,
    video_hash TEXT,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quality_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT NOT NULL,
    check_type TEXT NOT NULL,
    status TEXT NOT NULL,
    score REAL,
    details TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quality_story ON quality_checks(story_id);

CREATE TABLE IF NOT EXISTS originality_index (
    story_id TEXT PRIMARY KEY,
    title TEXT,
    logline TEXT,
    characters TEXT,
    structure TEXT,
    moral TEXT,
    fingerprint TEXT,
    updated_at TEXT NOT NULL,
    content_type TEXT NOT NULL DEFAULT 'KIDS'
);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if str(path) != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.execute(
                "INSERT INTO schema_meta(key, value) VALUES ('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(SCHEMA_VERSION),)
            )
            self._conn.commit()

    # Columns added after a table was first created: CREATE TABLE IF NOT EXISTS never adds them to an old file
    _ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
        ("stories", "content_type", "TEXT NOT NULL DEFAULT 'KIDS'"),
        ("originality_index", "content_type", "TEXT NOT NULL DEFAULT 'KIDS'"),
    )

    def _migrate(self) -> None:
        """Idempotent: adds each missing column once; existing rows get the default (kids stories)."""
        for table, column, definition in self._ADDED_COLUMNS:
            existing = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    # -- stories ------------------------------------------------------------

    def upsert_story(self, story_id: str, **fields: Any) -> None:
        now = utc_now_iso()
        fields = {k: v for k, v in fields.items() if k in _STORY_COLUMNS}
        with self.transaction() as conn:
            exists = conn.execute("SELECT 1 FROM stories WHERE story_id = ?", (story_id,)).fetchone()
            if exists:
                if not fields:
                    return
                fields["updated_at"] = now
                assignments = ", ".join(f"{k} = ?" for k in fields)
                conn.execute(f"UPDATE stories SET {assignments} WHERE story_id = ?", (*fields.values(), story_id))
            else:
                fields.setdefault("status", "PENDING")
                fields["created_at"] = now
                fields["updated_at"] = now
                columns = ", ".join(["story_id", *fields])
                placeholders = ", ".join("?" for _ in range(len(fields) + 1))
                conn.execute(f"INSERT INTO stories ({columns}) VALUES ({placeholders})", (story_id, *fields.values()))

    def get_story(self, story_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM stories WHERE story_id = ?", (story_id,))
        return rows[0] if rows else None

    def list_stories(self, statuses: list[str] | None = None) -> list[dict[str, Any]]:
        if statuses:
            marks = ", ".join("?" for _ in statuses)
            return self._query(f"SELECT * FROM stories WHERE status IN ({marks}) ORDER BY story_id", tuple(statuses))
        return self._query("SELECT * FROM stories ORDER BY story_id")

    def status_counts(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self._query("SELECT status, COUNT(*) AS n FROM stories GROUP BY status")}

    # -- scenes -------------------------------------------------------------

    def upsert_scene(self, story_id: str, scene_number: int, **fields: Any) -> None:
        allowed = {"narration", "duration", "image_path", "audio_path", "status"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        with self.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO scenes (story_id, scene_number) VALUES (?, ?)", (story_id, scene_number)
            )
            if fields:
                assignments = ", ".join(f"{k} = ?" for k in fields)
                conn.execute(
                    f"UPDATE scenes SET {assignments} WHERE story_id = ? AND scene_number = ?",
                    (*fields.values(), story_id, scene_number),
                )

    def delete_scenes_above(self, story_id: str, max_scene_number: int) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM scenes WHERE story_id = ? AND scene_number > ?", (story_id, max_scene_number))

    def list_scenes(self, story_id: str) -> list[dict[str, Any]]:
        return self._query("SELECT * FROM scenes WHERE story_id = ? ORDER BY scene_number", (story_id,))

    # -- assets -------------------------------------------------------------

    def add_asset(self, story_id: str, asset: dict[str, Any]) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO assets (story_id, type, path, hash, provider, model, prompt_version, pipeline_version,
                   input_hash, request_id, cached, size_bytes, metadata, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    story_id,
                    asset["type"],
                    asset["path"],
                    asset["hash"],
                    asset.get("provider"),
                    asset.get("model"),
                    asset.get("prompt_version"),
                    asset.get("pipeline_version"),
                    asset.get("input_hash"),
                    asset.get("request_id"),
                    int(bool(asset.get("cached"))),
                    asset.get("size_bytes"),
                    json.dumps(asset.get("metadata") or {}, ensure_ascii=False, default=str),
                    asset.get("created_at") or utc_now_iso(),
                ),
            )

    def list_assets(self, story_id: str | None = None) -> list[dict[str, Any]]:
        if story_id:
            return self._query("SELECT * FROM assets WHERE story_id = ? ORDER BY id", (story_id,))
        return self._query("SELECT * FROM assets ORDER BY id DESC LIMIT 500")

    # -- pipeline runs ------------------------------------------------------

    def start_run(self, story_id: str, stage: str) -> int:
        with self.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO pipeline_runs (story_id, stage, status, started_at) VALUES (?, ?, 'RUNNING', ?)",
                (story_id, stage, utc_now_iso()),
            )
            return int(cursor.lastrowid or 0)

    def finish_run(self, run_id: int, status: str, duration_ms: int, error: str | None = None,
                   details: dict[str, Any] | None = None) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE pipeline_runs SET status = ?, finished_at = ?, duration_ms = ?, error = ?, details = ? WHERE id = ?",
                (status, utc_now_iso(), duration_ms, error, json.dumps(details or {}, default=str), run_id),
            )

    def list_runs(self, story_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        if story_id:
            return self._query("SELECT * FROM pipeline_runs WHERE story_id = ? ORDER BY id DESC LIMIT ?", (story_id, limit))
        return self._query("SELECT * FROM pipeline_runs ORDER BY id DESC LIMIT ?", (limit,))

    # -- api usage / cost ---------------------------------------------------

    def record_api_usage(self, *, story_id: str | None, batch_id: str | None, stage: str, provider: str,
                         model: str, units: float, unit_type: str, cost_usd: float, estimated: bool = True,
                         request_id: str | None = None, cached: bool = False) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO api_usage (story_id, batch_id, stage, provider, model, units, unit_type, cost_usd,
                   estimated, request_id, cached, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (story_id, batch_id, stage, provider, model, units, unit_type, cost_usd, int(estimated),
                 request_id, int(cached), utc_now_iso()),
            )

    def story_cost(self, story_id: str) -> float:
        rows = self._query("SELECT COALESCE(SUM(cost_usd), 0) AS total FROM api_usage WHERE story_id = ?", (story_id,))
        return float(rows[0]["total"])

    def batch_cost(self, batch_id: str) -> float:
        rows = self._query("SELECT COALESCE(SUM(cost_usd), 0) AS total FROM api_usage WHERE batch_id = ?", (batch_id,))
        return float(rows[0]["total"])

    def cost_summary(self) -> list[dict[str, Any]]:
        return self._query(
            """SELECT provider, model, COUNT(*) AS calls, SUM(units) AS units, SUM(cost_usd) AS cost_usd,
               SUM(cached) AS cached_calls FROM api_usage GROUP BY provider, model ORDER BY cost_usd DESC"""
        )

    # -- youtube uploads ----------------------------------------------------

    def get_upload(self, story_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM youtube_uploads WHERE story_id = ?", (story_id,))
        return rows[0] if rows else None

    def upsert_upload(self, story_id: str, **fields: Any) -> None:
        allowed = {"marker", "video_id", "url", "state", "privacy_status", "upload_status", "processing_status",
                   "failure_reason", "video_hash"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        now = utc_now_iso()
        with self.transaction() as conn:
            exists = conn.execute("SELECT 1 FROM youtube_uploads WHERE story_id = ?", (story_id,)).fetchone()
            if exists:
                fields["updated_at"] = now
                assignments = ", ".join(f"{k} = ?" for k in fields)
                conn.execute(f"UPDATE youtube_uploads SET {assignments} WHERE story_id = ?", (*fields.values(), story_id))
            else:
                fields.setdefault("state", "UPLOADING")
                fields.setdefault("marker", "")
                fields["started_at"] = now
                fields["updated_at"] = now
                columns = ", ".join(["story_id", *fields])
                placeholders = ", ".join("?" for _ in range(len(fields) + 1))
                conn.execute(f"INSERT INTO youtube_uploads ({columns}) VALUES ({placeholders})",
                             (story_id, *fields.values()))

    def list_uploads(self) -> list[dict[str, Any]]:
        return self._query("SELECT * FROM youtube_uploads ORDER BY updated_at DESC")

    # -- quality ------------------------------------------------------------

    def add_quality_check(self, story_id: str, check_type: str, status: str, score: float,
                          details: dict[str, Any]) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO quality_checks (story_id, check_type, status, score, details, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (story_id, check_type, status, score, json.dumps(details, ensure_ascii=False, default=str), utc_now_iso()),
            )

    def list_quality_checks(self, story_id: str | None = None) -> list[dict[str, Any]]:
        if story_id:
            return self._query("SELECT * FROM quality_checks WHERE story_id = ? ORDER BY id DESC", (story_id,))
        return self._query("SELECT * FROM quality_checks ORDER BY id DESC LIMIT 500")

    # -- originality --------------------------------------------------------

    def upsert_originality(self, story_id: str, *, title: str, logline: str, characters: list[str],
                           structure: list[str], moral: str, fingerprint: str, content_type: str = "KIDS") -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO originality_index (story_id, title, logline, characters, structure, moral, fingerprint,
                                                  updated_at, content_type)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(story_id) DO UPDATE SET title=excluded.title, logline=excluded.logline,
                   characters=excluded.characters, structure=excluded.structure, moral=excluded.moral,
                   fingerprint=excluded.fingerprint, updated_at=excluded.updated_at,
                   content_type=excluded.content_type""",
                (story_id, title, logline, json.dumps(characters, ensure_ascii=False),
                 json.dumps(structure, ensure_ascii=False), moral, fingerprint, utc_now_iso(), content_type),
            )

    def list_originality(self, exclude_story_id: str | None = None,
                         content_type: str | None = None) -> list[dict[str, Any]]:
        """Fingerprints to compare against. With `content_type`, only that kind: a documentary about wolves is
        not a copy of a bedtime story about a puppy."""
        if content_type:
            rows = self._query("SELECT * FROM originality_index WHERE story_id != ? AND content_type = ?",
                               (exclude_story_id or "", content_type))
        else:
            rows = self._query("SELECT * FROM originality_index WHERE story_id != ?", (exclude_story_id or "",))
        for row in rows:
            row["characters"] = json.loads(row["characters"] or "[]")
            row["structure"] = json.loads(row["structure"] or "[]")
        return rows


_STORY_COLUMNS = {
    "title", "status", "error_code", "started_at", "completed_at", "script_path", "manifest_path", "audio_path",
    "thumbnail_path", "video_path", "youtube_video_id", "youtube_url", "error_message", "retry_count",
    "estimated_cost", "input_hash", "content_type",
}
