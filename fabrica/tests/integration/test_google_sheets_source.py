"""Google Sheets input source against a fake Sheets API (no network)."""

from datetime import datetime

import pytest

from kids_story_factory.spreadsheet.reader import GENERATED_COLUMNS, REQUIRED_COLUMNS
from kids_story_factory.spreadsheet.source import (
    GoogleSheetSource,
    LocalXlsxSource,
    SpreadsheetSourceError,
    column_letter,
    is_google_sheet,
    open_source,
    parse_google_sheet_ref,
)
from kids_story_factory.spreadsheet.validator import validate_sheet
from tests.conftest import make_settings

URL = "https://docs.google.com/spreadsheets/d/1ExemploPlanilhaFicticia000000000/edit?gid=1002045213#gid=1002045213"


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeSheets:
    def __init__(self, raw, shown, title="Stories", sheet_id=1002045213, columns=26):
        self.raw, self.shown = raw, shown
        self.title, self.sheet_id, self.columns = title, sheet_id, columns
        self.updates, self.batch, self.dimension_requests = [], [], []

    def spreadsheets(self):
        outer = self

        class Values:
            def get(self, **kw):
                grid = outer.raw if kw["valueRenderOption"] == "UNFORMATTED_VALUE" else outer.shown
                return _Req(lambda: {"values": grid})

            def update(self, **kw):
                return _Req(lambda: outer.updates.append(kw) or {})

            def batchUpdate(self, **kw):
                return _Req(lambda: outer.batch.append(kw) or {})

        class Spreadsheets:
            def get(self, **kw):
                return _Req(lambda: {"sheets": [{"properties": {"title": outer.title, "sheetId": outer.sheet_id,
                                                                "gridProperties": {"columnCount": outer.columns}}}]})

            def values(self):
                return Values()

            def batchUpdate(self, **kw):
                return _Req(lambda: outer.dimension_requests.append(kw) or {})

        return Spreadsheets()


def _row(story_id, **extra):
    base = {"story_id": story_id, "title_seed": "Pode errar", "theme": "errar faz parte", "age_min": 3, "age_max": 6,
            "duration_minutes": 5, "protagonist": "Alice", "supporting_characters": "Bia", "setting": "casa",
            "moral": "errar ensina", "language": "pt-BR", "voice_id": "", "visual_style": "", "music_mood": "",
            "publication_status": "PENDING", "scheduled_at": ""}
    base.update(extra)
    return [base[c] for c in REQUIRED_COLUMNS]


def test_url_parsing_and_detection():
    assert is_google_sheet(URL) and not is_google_sheet("input/stories.xlsx")
    assert parse_google_sheet_ref(URL) == ("1ExemploPlanilhaFicticia000000000", 1002045213)
    assert parse_google_sheet_ref("gsheet:1ExemploPlanilhaFicticia000000000") == ("1ExemploPlanilhaFicticia000000000", None)
    assert column_letter(1) == "A" and column_letter(26) == "Z" and column_letter(28) == "AB"
    with pytest.raises(SpreadsheetSourceError):
        parse_google_sheet_ref("https://example.com/sheet")


def test_open_source_picks_implementation(project):
    settings = make_settings(project)
    assert isinstance(open_source(settings, URL), GoogleSheetSource)
    assert isinstance(open_source(settings, "input/x.xlsx"), LocalXlsxSource)


def test_read_keeps_story_id_text_and_converts_dates(project):
    settings = make_settings(project, overrides={"providers": {"tts": "mock"}})
    header = list(REQUIRED_COLUMNS)
    raw = [header, _row(3, scheduled_at=46300.75), _row(4), ["", "", ""]]
    shown = [header, _row("003"), _row("004")]
    source = GoogleSheetSource(settings, URL, service=FakeSheets(raw, shown))
    data = source.read()
    assert [r.values["story_id"] for r in data.rows] == ["003", "004"]
    assert isinstance(data.rows[0].values["scheduled_at"], datetime)
    validation = validate_sheet(data, settings)
    assert [s.story_id for s in validation.valid_stories] == ["003", "004"]
    assert validation.valid_stories[0].duration_minutes == 5


def test_write_back_adds_generated_columns_and_updates_rows(project):
    settings = make_settings(project)
    header = list(REQUIRED_COLUMNS)
    fake = FakeSheets([header, _row(3)], [header, _row("003")], columns=len(header))
    source = GoogleSheetSource(settings, URL, service=fake)
    ok = source.write_back({"003": {"status": "PUBLISHED", "youtube_video_id": "M49", "theme": "hacked"},
                            "999": {"status": "X"}})
    assert ok
    assert fake.dimension_requests[0]["body"]["requests"][0]["appendDimension"]["length"] == len(GENERATED_COLUMNS)
    assert fake.updates[0]["body"]["values"] == [list(GENERATED_COLUMNS)]
    written = {d["range"]: d["values"][0][0] for d in fake.batch[0]["body"]["data"]}
    status_col = column_letter(len(header) + GENERATED_COLUMNS.index("status") + 1)
    assert written == {f"'Stories'!{status_col}2": "PUBLISHED",
                       f"'Stories'!{column_letter(len(header) + GENERATED_COLUMNS.index('youtube_video_id') + 1)}2": "M49"}


def test_missing_tab_and_uploaded_xlsx_errors(project):
    settings = make_settings(project)
    source = GoogleSheetSource(settings, URL.replace("gid=1002045213", "gid=5"), service=FakeSheets([], [], title="Plan1"))
    with pytest.raises(SpreadsheetSourceError, match="worksheet 'Stories' not found"):
        source.read()

    class XlsxError(Exception):
        pass

    broken = GoogleSheetSource(settings, URL, service=FakeSheets([], []))
    message = broken._explain(XlsxError("This operation is not supported for this document"), "open spreadsheet")
    assert "Save as Google Sheets" in message


def test_write_back_failure_never_raises(project):
    settings = make_settings(project)

    class Exploding(FakeSheets):
        def spreadsheets(self):
            raise RuntimeError("network down")

    assert GoogleSheetSource(settings, URL, service=Exploding([], [])).write_back({"003": {"status": "X"}}) is False
