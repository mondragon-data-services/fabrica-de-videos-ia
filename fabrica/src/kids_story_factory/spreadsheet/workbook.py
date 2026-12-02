"""Every tab of the input spreadsheet, one per enabled content profile (kids stories, documentaries).

The kids tab is required, exactly as before. The documentary tab is optional: while it does not exist the
pipeline simply has no documentaries, and the kids stories keep working.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger
from kids_story_factory.models import ContentType
from kids_story_factory.profiles import ContentProfile, enabled_profiles, profile_for
from kids_story_factory.spreadsheet.reader import SheetData
from kids_story_factory.spreadsheet.source import GoogleSheetSource, SpreadsheetSource, WorksheetNotFound, open_source
from kids_story_factory.spreadsheet.validator import SheetValidation, validate_workbook

logger = get_logger(__name__)


@dataclass
class TabRead:
    profile: ContentProfile
    data: SheetData | None = None
    # The tab does not exist (only possible for optional tabs)
    missing: bool = False
    # Documentaries pasted as .md files (one SheetData per file); only the documentary profile has any
    markdown: list[SheetData] = field(default_factory=list)


def _worksheet_arg(profile: ContentProfile) -> str | None:
    # None = the kids tab, which keeps its URL #gid= fallback in GoogleSheetSource
    return None if profile.is_kids else profile.worksheet


def source_for(settings: Settings, content_type: ContentType | str, reference: str | Path | None = None,
               service: Any | None = None) -> SpreadsheetSource:
    """The source of one content type's tab (used to write statuses back to the right tab)."""
    return open_source(settings, reference, worksheet=_worksheet_arg(profile_for(settings, content_type)),
                       service=service)


def read_tabs(settings: Settings, reference: str | Path | None = None) -> list[TabRead]:
    """Read every enabled tab. A missing kids tab raises (as it always did); a missing optional tab is reported."""
    results: list[TabRead] = []
    service: Any | None = None
    for profile in enabled_profiles(settings):
        source = open_source(settings, reference, worksheet=_worksheet_arg(profile), service=service)
        data: SheetData | None
        try:
            data = source.read()
        except WorksheetNotFound:
            if profile.is_kids:
                raise
            logger.info("tab '%s' not found: no %s yet", profile.worksheet, profile.label_plural.lower())
            data = None
        # After the first read the client is authorized: every other tab reuses it
        if isinstance(source, GoogleSheetSource) and service is None:
            service = source._service  # noqa: SLF001
        results.append(TabRead(profile=profile, data=data, missing=data is None,
                               markdown=_markdown_tabs(settings, profile)))
    return results


def _markdown_tabs(settings: Settings, profile: ContentProfile) -> list[SheetData]:
    if profile.content_type is not ContentType.DOCUMENTARY:
        return []
    from kids_story_factory.spreadsheet.markdown import MarkdownFolderSource

    return MarkdownFolderSource(settings).read()


def validate_tabs(tabs: list[TabRead], settings: Settings) -> SheetValidation:
    warnings = [f"tab '{t.profile.worksheet}' not found: create it to add {t.profile.label_plural.lower()}"
                for t in tabs if t.missing and not t.markdown]
    pairs = [(t.profile.content_type, t.data) for t in tabs if t.data is not None]
    pairs += [(t.profile.content_type, md) for t in tabs for md in t.markdown]
    validation = validate_workbook(pairs, settings, tab_warnings=warnings)
    validation.tab_gids = {t.profile.content_type.value: t.data.sheet_gid for t in tabs
                           if t.data is not None and t.data.sheet_gid is not None}
    return validation


def load_validation(settings: Settings, reference: str | Path | None = None) -> SheetValidation:
    """Read and validate every tab: the single entry point for the CLI and the app."""
    return validate_tabs(read_tabs(settings, reference), settings)
