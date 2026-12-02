"""Spreadsheet sources: a local .xlsx file or a Google Sheets spreadsheet (by URL or id).

Both return the same SheetData for validation and accept the same write-back updates, so the rest of the
pipeline does not care where the input lives.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger
from kids_story_factory.spreadsheet.reader import (
    GENERATED_COLUMNS,
    SHEET_NAME,
    SheetData,
    SheetNotFound,
    SheetRow,
    normalize_cell,
    normalize_header,
    read_sheet,
    write_back,
)

logger = get_logger(__name__)

_SHEET_URL = re.compile(r"docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})")
_GID = re.compile(r"[#&?]gid=(\d+)")
_BARE_ID = re.compile(r"^[A-Za-z0-9_-]{30,}$")
DATE_COLUMNS = {"scheduled_at"}
TEXT_COLUMNS = {"story_id"}  # keep leading zeros exactly as displayed (e.g. "003")


class SpreadsheetSourceError(RuntimeError):
    pass


class WorksheetNotFound(SpreadsheetSourceError):
    """The spreadsheet has no such tab (for the optional documentary tab this just means 'none yet')."""


def is_google_sheet(reference: str | Path | None) -> bool:
    text = str(reference or "")
    return bool(_SHEET_URL.search(text) or text.startswith("gsheet:"))


def parse_google_sheet_ref(reference: str) -> tuple[str, int | None]:
    text = reference.strip()
    if text.startswith("gsheet:"):
        text = text[len("gsheet:"):]
    match = _SHEET_URL.search(text)
    spreadsheet_id = match.group(1) if match else (text if _BARE_ID.match(text) else "")
    if not spreadsheet_id:
        raise SpreadsheetSourceError(f"not a Google Sheets URL or id: {reference!r}")
    gid = _GID.search(text)
    return spreadsheet_id, int(gid.group(1)) if gid else None


def column_letter(index: int) -> str:
    """1 -> A, 27 -> AA."""
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def serial_to_datetime(value: float) -> datetime:
    """Google Sheets serial date (days since 1899-12-30) -> UTC datetime."""
    return datetime(1899, 12, 30, tzinfo=UTC) + timedelta(days=float(value))


class SpreadsheetSource(ABC):
    location: str

    @abstractmethod
    def read(self) -> SheetData: ...

    @abstractmethod
    def write_back(self, updates: dict[str, dict[str, Any]]) -> bool: ...

    @property
    @abstractmethod
    def kind(self) -> str: ...


class LocalXlsxSource(SpreadsheetSource):
    def __init__(self, path: Path, worksheet: str = SHEET_NAME) -> None:
        self.path = path
        self.worksheet = worksheet
        self.location = str(path)

    @property
    def kind(self) -> str:
        return "xlsx"

    def read(self) -> SheetData:
        try:
            return read_sheet(self.path, self.worksheet)
        except SheetNotFound as exc:
            raise WorksheetNotFound(str(exc)) from exc

    def write_back(self, updates: dict[str, dict[str, Any]]) -> bool:
        if not self.path.exists():
            return False
        return write_back(self.path, updates, self.worksheet)


class GoogleSheetSource(SpreadsheetSource):
    def __init__(self, settings: Settings, reference: str, service: Any | None = None,
                 worksheet: str | None = None) -> None:
        """`worksheet=None` is the kids tab (google_sheets.worksheet, falling back to the URL's #gid=);
        any other tab is matched by name only."""
        self.settings = settings
        self.spreadsheet_id, self.gid = parse_google_sheet_ref(reference)
        self.location = reference
        self.worksheet = worksheet
        self._service = service
        self._tab: dict[str, Any] | None = None

    @property
    def kind(self) -> str:
        return "google_sheets"

    # -- API plumbing ---------------------------------------------------------

    def service(self) -> Any:
        if self._service is None:
            from googleapiclient.discovery import build

            from kids_story_factory.google_auth import load_google_credentials

            cfg = self.settings.google_sheets
            credentials = load_google_credentials(self.settings, token_path=self.settings.path(cfg.token_path),
                                                  scopes=cfg.scopes, interactive=False, auth_command="sheets-auth")
            self._service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
        return self._service

    def _call(self, request: Any, action: str) -> Any:
        try:
            return request.execute()
        except Exception as exc:  # noqa: BLE001 - translated into an actionable message
            raise SpreadsheetSourceError(self._explain(exc, action)) from exc

    def _explain(self, exc: Exception, action: str) -> str:
        text = str(exc)
        status = getattr(getattr(exc, "resp", None), "status", None)
        if "not supported for this document" in text:
            return (f"{action}: the Drive file is an uploaded .xlsx, not a native Google Sheet. Open it in Google "
                    "Sheets and use File → Save as Google Sheets, then use the new link.")
        if "has not been used" in text or "is disabled" in text or "SERVICE_DISABLED" in text:
            return (f"{action}: the Google Sheets API is not enabled for the OAuth project. Enable 'Google Sheets API' "
                    "in Google Cloud Console → APIs & Services → Library.")
        if status == 403:
            return (f"{action}: permission denied — the Google account authorized with 'sheets-auth' cannot access "
                    "this spreadsheet (share it with that account or re-run sheets-auth with the owner account).")
        if status == 404:
            return f"{action}: spreadsheet {self.spreadsheet_id} not found for the authorized Google account."
        return f"{action}: Google Sheets API error: {text[:300]}"

    def tab(self) -> dict[str, Any]:
        if self._tab is None:
            meta = self._call(self.service().spreadsheets().get(
                spreadsheetId=self.spreadsheet_id, fields="properties.title,sheets.properties"), "open spreadsheet")
            sheets = [s["properties"] for s in meta.get("sheets", [])]
            name = self.worksheet or self.settings.google_sheets.worksheet
            wanted = name.strip().lower()
            chosen = next((s for s in sheets if s.get("title", "").strip().lower() == wanted), None)
            # The URL's #gid= points at the kids tab only; an explicit tab must exist by name
            if chosen is None and self.gid is not None and self.worksheet is None:
                chosen = next((s for s in sheets if s.get("sheetId") == self.gid), None)
            if chosen is None:
                titles = [s.get("title") for s in sheets]
                setting = "google_sheets.worksheet" if self.worksheet is None else "documentary.worksheet"
                raise WorksheetNotFound(f"worksheet '{name}' not found (tabs: {titles}); rename the tab or set "
                                        f"{setting}")
            self._tab = chosen
        return self._tab

    def _range(self, a1: str = "") -> str:
        title = self.tab()["title"].replace("'", "''")
        return f"'{title}'!{a1}" if a1 else f"'{title}'"

    def _grid(self, render: str) -> list[list[Any]]:
        response = self._call(self.service().spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id, range=self._range(), valueRenderOption=render,
            dateTimeRenderOption="SERIAL_NUMBER", majorDimension="ROWS"), "read values")
        return response.get("values", [])

    # -- SpreadsheetSource ----------------------------------------------------

    def read(self) -> SheetData:
        raw = self._grid("UNFORMATTED_VALUE")
        shown = self._grid("FORMATTED_VALUE")
        if not raw:
            raise SpreadsheetSourceError(f"worksheet '{self.tab()['title']}' is empty")
        headers = [normalize_header(h) for h in raw[0]]
        rows: list[SheetRow] = []
        for index, row in enumerate(raw[1:], start=2):
            if not any(cell not in (None, "") for cell in row):
                continue
            display = shown[index - 1] if index - 1 < len(shown) else []
            values: dict[str, Any] = {}
            for col, header in enumerate(headers):
                if not header:
                    continue
                value = row[col] if col < len(row) else None
                if header in TEXT_COLUMNS and col < len(display):
                    value = display[col]
                elif header in DATE_COLUMNS and isinstance(value, int | float) and not isinstance(value, bool):
                    value = serial_to_datetime(value)
                values[header] = None if value == "" else value
            rows.append(SheetRow(row_number=index, values=values))
        return SheetData(path=Path(f"gsheet_{self.spreadsheet_id}"), headers=[h for h in headers if h], rows=rows,
                         worksheet=self.tab()["title"], sheet_gid=self.tab().get("sheetId"))

    def write_back(self, updates: dict[str, dict[str, Any]]) -> bool:
        if not updates:
            return True
        try:
            header_row = self._grid("FORMATTED_VALUE")
            headers = [normalize_header(h) for h in (header_row[0] if header_row else [])]
            missing = [c for c in GENERATED_COLUMNS if c not in headers]
            sheets_api = self.service().spreadsheets()
            needed_columns = len(headers) + len(missing)
            grid_columns = int(self.tab().get("gridProperties", {}).get("columnCount", 26))
            if needed_columns > grid_columns:
                self._call(sheets_api.batchUpdate(spreadsheetId=self.spreadsheet_id, body={"requests": [{
                    "appendDimension": {"sheetId": self.tab()["sheetId"], "dimension": "COLUMNS",
                                        "length": needed_columns - grid_columns}}]}), "add columns")
            if missing:
                start = column_letter(len(headers) + 1)
                self._call(sheets_api.values().update(
                    spreadsheetId=self.spreadsheet_id, range=self._range(f"{start}1"), valueInputOption="RAW",
                    body={"values": [missing]}), "add generated column headers")
                headers += missing
            position = {name: i + 1 for i, name in enumerate(headers)}
            id_col = position.get("story_id")
            if id_col is None:
                return False
            row_of = {normalize_cell(r[id_col - 1]): n for n, r in enumerate(header_row[1:], start=2)
                      if len(r) >= id_col and normalize_cell(r[id_col - 1])}
            data = []
            for story_id, fields in updates.items():
                row = row_of.get(story_id)
                if row is None:
                    continue
                for key, value in fields.items():
                    if key in position and (key in GENERATED_COLUMNS or key == "publication_status"):
                        cell = "" if value is None else value
                        data.append({"range": self._range(f"{column_letter(position[key])}{row}"),
                                     "values": [[cell]]})
            if data:
                self._call(sheets_api.values().batchUpdate(spreadsheetId=self.spreadsheet_id, body={
                    "valueInputOption": "RAW", "data": data}), "write statuses")
            return True
        except Exception as exc:  # noqa: BLE001 - write-back must never break a production run
            logger.warning("Google Sheets write-back skipped: %s", exc)
            return False


def open_source(settings: Settings, reference: str | Path | None = None, worksheet: str | None = None,
                service: Any | None = None) -> SpreadsheetSource:
    """Source for one tab: `worksheet=None` is the kids tab (google_sheets.worksheet)."""
    ref = str(reference) if reference else settings.paths.input
    if is_google_sheet(ref):
        return GoogleSheetSource(settings, ref, service=service, worksheet=worksheet)
    return LocalXlsxSource(settings.path(ref), worksheet or settings.google_sheets.worksheet)
