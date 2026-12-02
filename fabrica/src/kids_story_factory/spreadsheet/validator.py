"""Row validation: types, ranges, language, duplicates. Produces StoryInput or errors."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from kids_story_factory.config import Settings
from kids_story_factory.models import ContentType, StoryInput
from kids_story_factory.profiles import ContentProfile, profile_for
from kids_story_factory.spreadsheet.reader import DOCUMENTARY_COLUMNS, SheetData, SheetRow, normalize_cell

LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[A-Z]{2})?$")
STORY_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
VALID_PUBLICATION_STATUS = {"PENDING", "PRIVATE", "UNLISTED", "PUBLISHED", "SKIP"}
VALID_PRIVACY = {"", "private", "unlisted", "public"}
NON_EMPTY_TEXT = ("title_seed", "theme", "protagonist", "setting", "moral")


@dataclass
class RowValidation:
    row_number: int
    story_id: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    story: StoryInput | None = None
    values: dict[str, Any] = field(default_factory=dict)  # raw cells, useful to show invalid rows
    content_type: ContentType = ContentType.KIDS
    # The tab the row lives in ("row 2" exists in every tab)
    worksheet: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors and self.story is not None

    @property
    def location(self) -> str:
        return f"row {self.row_number} of {self.worksheet}" if self.worksheet else f"row {self.row_number}"


@dataclass
class SheetValidation:
    missing_columns: list[str]
    rows: list[RowValidation]
    # Problems with a whole tab that do not stop the other tabs (e.g. the documentary tab does not exist yet)
    tab_warnings: list[str] = field(default_factory=list)
    # Google Sheets tab id per content type value, to link straight to a tab
    tab_gids: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.missing_columns and all(r.ok for r in self.rows)

    @property
    def valid_stories(self) -> list[StoryInput]:
        return [r.story for r in self.rows if r.ok and r.story is not None]

    def error_lines(self) -> list[str]:
        lines = [f"missing required column: {c}" for c in self.missing_columns]
        for row in self.rows:
            # Kids rows keep their historical "row N"; other tabs name themselves
            where = (f"{row.worksheet} row {row.row_number}" if row.worksheet and row.content_type is not ContentType.KIDS
                     else f"row {row.row_number}")
            lines.extend(f"{where} (story_id={row.story_id or '?'}): {e}" for e in row.errors)
        return lines


def _parse_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _check_identity(result: RowValidation, row: SheetRow, profile: ContentProfile) -> None:
    story_id = row.story_id
    if not story_id:
        result.errors.append("story_id is empty")
    elif not STORY_ID_RE.match(story_id):
        result.errors.append("story_id must contain only letters, digits, '_', '-', '.' (max 64 chars)")
    # The tab decides the content type; a content_type cell may only confirm it
    declared = normalize_cell(row.values.get("content_type")).upper()
    if declared and declared != profile.content_type.value:
        result.errors.append(f"content_type '{declared}' does not match this tab "
                             f"({profile.worksheet} holds {profile.content_type.value} rows)")


def _as_int(result: RowValidation, values: dict[str, Any], column: str) -> int | None:
    try:
        number = float(values.get(column))
        if not number.is_integer():
            raise ValueError
        return int(number)
    except (TypeError, ValueError):
        result.errors.append(f"{column} must be an integer")
        return None


def _check_ages(result: RowValidation, values: dict[str, Any], profile: ContentProfile) -> tuple[int | None, int | None]:
    age_min, age_max = _as_int(result, values, "age_min"), _as_int(result, values, "age_max")
    if age_min is not None and age_max is not None:
        if not profile.allows_age(age_min) or not profile.allows_age(age_max):
            result.errors.append("age_min/age_max must be between 0 and 12 (children's content)" if profile.is_kids
                                 else f"age_min/age_max must be between {profile.min_age} and {profile.max_age}")
        if age_min > age_max:
            result.errors.append("age_min must be <= age_max")
    return age_min, age_max


def _check_duration(result: RowValidation, values: dict[str, Any], settings: Settings) -> float | None:
    try:
        duration = float(values.get("duration_minutes"))
    except (TypeError, ValueError):
        result.errors.append("duration_minutes must be a number")
        return None
    if not settings.story.min_duration_minutes <= duration <= settings.story.max_duration_minutes:
        result.errors.append(
            f"duration_minutes must be between {settings.story.min_duration_minutes:g} and "
            f"{settings.story.max_duration_minutes:g}"
        )
    return duration


def _check_choices(result: RowValidation, values: dict[str, Any]) -> tuple[str, str, str]:
    publication_status = (normalize_cell(values.get("publication_status")) or "PENDING").upper()
    if publication_status not in VALID_PUBLICATION_STATUS:
        result.errors.append(f"publication_status must be one of {sorted(VALID_PUBLICATION_STATUS)}")
    privacy = normalize_cell(values.get("youtube_privacy")).lower()
    if privacy not in VALID_PRIVACY:
        result.errors.append("youtube_privacy must be private, unlisted or public")
    approval = normalize_cell(values.get("approval_mode")).upper()
    if approval not in {"", "AUTO", "HUMAN_APPROVAL"}:
        result.errors.append("approval_mode must be AUTO or HUMAN_APPROVAL")
    return publication_status, privacy, approval


def _check_schedule(result: RowValidation, values: dict[str, Any]) -> datetime | None:
    try:
        scheduled_at = _parse_datetime(values.get("scheduled_at"))
    except ValueError:
        result.errors.append("scheduled_at must be an ISO datetime (e.g. 2026-10-01T18:00:00Z)")
        return None
    if scheduled_at and scheduled_at <= datetime.now(UTC):
        result.warnings.append("scheduled_at is in the past; it will be ignored at upload time")
    return scheduled_at


def _check_voice(result: RowValidation, values: dict[str, Any], settings: Settings, profile: ContentProfile) -> None:
    if not normalize_cell(values.get("voice_id")) and not (
        profile.default_voice_id or settings.elevenlabs.voice_id or settings.secrets.elevenlabs_default_voice_id
    ) and settings.providers.tts != "mock":
        result.errors.append("voice_id is empty and no default ElevenLabs voice is configured")


def _music_mood(result: RowValidation, values: dict[str, Any], profile: ContentProfile) -> str:
    mood = normalize_cell(values.get("music_mood"))
    if not mood:
        result.warnings.append(f"music_mood is empty; the default '{profile.default_music_mood}' mood will be used")
    return mood or profile.default_music_mood


def validate_row(row: SheetRow, settings: Settings, content_type: ContentType | str = ContentType.KIDS,
                 worksheet: str = "") -> RowValidation:
    """Check one row against the rules of its tab's content type and build its StoryInput."""
    profile = profile_for(settings, content_type)
    values = row.values
    result = RowValidation(row_number=row.row_number, story_id=row.story_id, values=dict(row.values),
                           content_type=profile.content_type, worksheet=worksheet)

    _check_identity(result, row, profile)
    for column in NON_EMPTY_TEXT:
        if not normalize_cell(values.get(column)):
            result.errors.append(f"{column} is required")
    age_min, age_max = _check_ages(result, values, profile)
    duration = _check_duration(result, values, settings)
    language = normalize_cell(values.get("language")) or settings.story.default_language
    if not LANGUAGE_RE.match(language):
        result.errors.append(f"language '{language}' must look like 'pt-BR' or 'en'")
    publication_status, privacy, approval = _check_choices(result, values)
    scheduled_at = _check_schedule(result, values)
    _check_voice(result, values, settings, profile)
    music_mood = _music_mood(result, values, profile)
    if not profile.is_kids and not normalize_cell(values.get("key_facts")):
        result.warnings.append("key_facts is empty: without verified facts the script can only rely on general "
                               "knowledge; list the facts to use and what to avoid (EVITAR)")

    if result.errors:
        return result

    documentary = {} if profile.is_kids else {c: normalize_cell(values.get(c))
                                              for c in (*DOCUMENTARY_COLUMNS, "graphics_direction")
                                              if c != "content_type"}
    try:
        result.story = StoryInput(
            story_id=row.story_id,
            content_type=profile.content_type,
            title_seed=normalize_cell(values.get("title_seed")),
            theme=normalize_cell(values.get("theme")),
            age_min=age_min,
            age_max=age_max,
            duration_minutes=duration,
            protagonist=normalize_cell(values.get("protagonist")),
            supporting_characters=normalize_cell(values.get("supporting_characters")),
            setting=normalize_cell(values.get("setting")),
            moral=normalize_cell(values.get("moral")),
            language=language,
            voice_id=normalize_cell(values.get("voice_id")),
            visual_style=normalize_cell(values.get("visual_style")),
            music_mood=music_mood,
            publication_status=publication_status,
            scheduled_at=scheduled_at,
            youtube_title=normalize_cell(values.get("youtube_title")),
            youtube_description=normalize_cell(values.get("youtube_description")),
            youtube_tags=normalize_cell(values.get("youtube_tags")),
            youtube_category_id=normalize_cell(values.get("youtube_category_id")),
            youtube_playlist_id=normalize_cell(values.get("youtube_playlist_id")),
            youtube_privacy=privacy,
            youtube_language=normalize_cell(values.get("youtube_language")),
            approval_mode=approval,
            row_number=row.row_number,
            **documentary,
        )
    except ValidationError as exc:
        result.errors.extend(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
    return result


def _missing_columns(sheet: SheetData, profile: ContentProfile) -> list[str]:
    missing = sheet.missing_required_columns()
    return missing if profile.is_kids else [f"{profile.worksheet}: {c}" for c in missing]


def _validate_rows(sheet: SheetData, settings: Settings, profile: ContentProfile) -> list[RowValidation]:
    worksheet = sheet.worksheet or profile.worksheet
    return [validate_row(row, settings, profile.content_type, worksheet) for row in sheet.rows]


def validate_sheet(sheet: SheetData, settings: Settings,
                   content_type: ContentType | str = ContentType.KIDS) -> SheetValidation:
    """Validate one tab. Duplicate story ids are caught ignoring case: on Windows 'doc1' and 'DOC1' share a folder."""
    profile = profile_for(settings, content_type)
    rows = _validate_rows(sheet, settings, profile)
    _flag_duplicates(rows)
    return SheetValidation(missing_columns=_missing_columns(sheet, profile), rows=rows)


def _flag_duplicates(rows: list[RowValidation]) -> None:
    seen: dict[str, RowValidation] = {}
    for row in rows:
        if not row.story_id:
            continue
        key = row.story_id.casefold()
        first = seen.get(key)
        if first is None:
            seen[key] = row
            continue
        if first.worksheet == row.worksheet or not row.worksheet:
            row.errors.append(f"duplicate story_id (also on row {first.row_number})")
        else:
            row.errors.append(f"story_id '{row.story_id}' is already used on {first.location}; every story_id "
                              "must be unique across all tabs")
        row.story = None


def validate_workbook(tabs: list[tuple[ContentType, SheetData]], settings: Settings,
                      tab_warnings: list[str] | None = None) -> SheetValidation:
    """Validate every tab and merge them: one list of stories, ids unique across tabs (manifests, output
    folders and the database are keyed by story_id alone)."""
    rows: list[RowValidation] = []
    missing: list[str] = []
    for content_type, sheet in tabs:
        profile = profile_for(settings, content_type)
        rows.extend(_validate_rows(sheet, settings, profile))
        missing.extend(_missing_columns(sheet, profile))
    # Once over every tab: flags duplicates inside a tab and across tabs, each exactly once
    _flag_duplicates(rows)
    return SheetValidation(missing_columns=missing, rows=rows, tab_warnings=list(tab_warnings or []))
