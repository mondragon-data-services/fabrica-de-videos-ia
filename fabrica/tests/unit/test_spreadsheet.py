from pathlib import Path

from openpyxl import load_workbook

from kids_story_factory.spreadsheet.reader import (
    GENERATED_COLUMNS,
    REQUIRED_COLUMNS,
    SHEET_NAME,
    create_template,
    read_sheet,
    write_back,
)
from kids_story_factory.spreadsheet.validator import validate_sheet


def test_template_has_required_columns_and_valid_examples(tmp_path: Path, settings):
    path = create_template(tmp_path / "stories.xlsx")
    sheet = read_sheet(path)
    assert not sheet.missing_required_columns()
    assert set(GENERATED_COLUMNS) <= set(sheet.headers)
    validation = validate_sheet(sheet, settings.model_copy(update={"story": settings.story.model_copy(
        update={"min_duration_minutes": 5})}))
    assert validation.ok, validation.error_lines()
    assert [s.story_id for s in validation.valid_stories] == ["001", "002"]


def _sheet(tmp_path: Path, rows: list[dict]) -> Path:
    path = create_template(tmp_path / "s.xlsx", include_examples=False)
    wb = load_workbook(path)
    ws = wb[SHEET_NAME]
    headers = [c.value for c in ws[1]]
    for row in rows:
        ws.append([row.get(h) for h in headers])
    wb.save(path)
    return path


BASE = {"story_id": "A1", "title_seed": "t", "theme": "x", "age_min": 4, "age_max": 6, "duration_minutes": 2,
        "protagonist": "p", "setting": "s", "moral": "m", "language": "pt-BR", "voice_id": "v"}


def test_validation_errors_are_reported(tmp_path: Path, settings):
    path = _sheet(tmp_path, [
        BASE,
        {**BASE, "story_id": "A1"},  # duplicate
        {**BASE, "story_id": "B2", "age_min": 9, "age_max": 5},
        {**BASE, "story_id": "C3", "duration_minutes": 99},
        {**BASE, "story_id": "D4", "language": "portuguese"},
        {**BASE, "story_id": "bad id!", "theme": ""},
        {**BASE, "story_id": "E5", "scheduled_at": "not-a-date", "youtube_privacy": "secret"},
    ])
    validation = validate_sheet(read_sheet(path), settings)
    errors = {r.story_id: r.errors for r in validation.rows}
    assert any("duplicate" in e for e in validation.rows[1].errors)
    assert any("age_min must be <=" in e for e in errors["B2"])
    assert any("duration_minutes" in e for e in errors["C3"])
    assert any("language" in e for e in errors["D4"])
    assert any("story_id must contain" in e for e in errors["bad id!"])
    assert any("theme is required" in e for e in errors["bad id!"])
    assert any("scheduled_at" in e for e in errors["E5"]) and any("youtube_privacy" in e for e in errors["E5"])
    assert [s.story_id for s in validation.valid_stories] == ["A1"]


def test_numeric_story_id_is_normalised(tmp_path: Path, settings):
    path = _sheet(tmp_path, [{**BASE, "story_id": 7}])
    validation = validate_sheet(read_sheet(path), settings)
    assert validation.valid_stories[0].story_id == "7"


def test_missing_required_column(tmp_path: Path, settings):
    path = _sheet(tmp_path, [BASE])
    wb = load_workbook(path)
    ws = wb[SHEET_NAME]
    ws.delete_cols([c.value for c in ws[1]].index("moral") + 1)
    wb.save(path)
    validation = validate_sheet(read_sheet(path), settings)
    assert "moral" in validation.missing_columns and not validation.ok
    assert "moral" in REQUIRED_COLUMNS


def test_write_back_updates_generated_columns_only(tmp_path: Path, settings):
    path = _sheet(tmp_path, [BASE])
    assert write_back(path, {"A1": {"status": "READY_TO_UPLOAD", "video_path": "v.mp4", "theme": "hacked"}})
    row = read_sheet(path).rows[0].values
    assert row["status"] == "READY_TO_UPLOAD" and row["video_path"] == "v.mp4"
    assert row["theme"] == "x"
