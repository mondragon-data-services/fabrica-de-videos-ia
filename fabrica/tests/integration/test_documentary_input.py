"""Two-tab input: kids stories and documentaries read, validated, written back and indexed separately."""

import sqlite3
from pathlib import Path

import pytest
from openpyxl import load_workbook

from kids_story_factory.config import load_settings
from kids_story_factory.database import SCHEMA_VERSION, Database
from kids_story_factory.models import ContentType
from kids_story_factory.spreadsheet.reader import (
    DOCUMENTARY_SHEET_NAME,
    DOCUMENTARY_TAB_COLUMNS,
    REQUIRED_COLUMNS,
    SheetData,
    SheetRow,
    create_template,
    read_sheet,
)
from kids_story_factory.spreadsheet.source import GoogleSheetSource, WorksheetNotFound
from kids_story_factory.spreadsheet.validator import validate_row, validate_workbook
from kids_story_factory.spreadsheet.workbook import load_validation, read_tabs, source_for
from tests.conftest import make_settings

URL = "https://docs.google.com/spreadsheets/d/1ExemploPlanilhaFicticia000000000/edit#gid=1002045213"

KIDS = {"story_id": "001", "title_seed": "Lilo", "theme": "amizade", "age_min": 4, "age_max": 6,
        "duration_minutes": 5, "protagonist": "Lilo, uma coelha", "supporting_characters": "", "setting": "floresta",
        "moral": "ajudar é bom", "language": "pt-BR", "voice_id": "v", "visual_style": "", "music_mood": "calm",
        "publication_status": "PENDING", "scheduled_at": ""}
DOC = {**KIDS, "story_id": "DOC001", "title_seed": "Do Lobo ao Border Collie", "age_min": 9, "age_max": 99,
       "protagonist": "Nina, uma Border Collie", "moral": "confiança", "music_mood": "documentary",
       "content_type": "DOCUMENTARY", "audience": "família", "hook": "o olhar de Nina",
       "narrative_structure": "6 capítulos", "key_facts": "Hesperocyon, 40 milhões de anos. EVITAR: lobo-guará",
       "visual_direction": "pintura semi-realista"}


def _workbook(tmp: Path, kids_rows: list[dict], doc_rows: list[dict] | None, doc_tab: str | None = DOCUMENTARY_SHEET_NAME
              ) -> Path:
    path = create_template(tmp / "input" / "stories.xlsx", include_examples=False, documentary_sheet=doc_tab)
    workbook = load_workbook(path)
    for tab, rows in (("Stories", kids_rows), (doc_tab, doc_rows or [])):
        if not tab:
            continue
        sheet = workbook[tab]
        headers = [c.value for c in sheet[1]]
        for row in rows:
            sheet.append([row.get(h, "") for h in headers])
    workbook.save(path)
    return path


@pytest.fixture
def xlsx_settings(project, monkeypatch):
    def build(kids_rows, doc_rows=None, doc_tab=DOCUMENTARY_SHEET_NAME, overrides=None):
        path = _workbook(project, kids_rows, doc_rows, doc_tab)
        monkeypatch.setenv("KSF_INPUT", str(path))
        return make_settings(project, overrides)
    return build


# ---------------------------------------------------------------------------------------------- template & reader


def test_template_has_both_tabs_with_the_documentary_columns(tmp_path):
    path = create_template(tmp_path / "s.xlsx", include_examples=True)
    names = load_workbook(path).sheetnames
    assert names[:2] == ["Stories", DOCUMENTARY_SHEET_NAME]
    doc = read_sheet(path, DOCUMENTARY_SHEET_NAME)
    assert doc.worksheet == DOCUMENTARY_SHEET_NAME
    assert doc.headers[:len(DOCUMENTARY_TAB_COLUMNS)] == list(DOCUMENTARY_TAB_COLUMNS)
    assert not doc.missing_required_columns()
    assert doc.rows and doc.rows[0].story_id == "DOC001"


def test_example_rows_of_the_template_are_valid(project, tmp_path):
    path = create_template(tmp_path / "s.xlsx", include_examples=True)
    validation = load_validation(make_settings(project), str(path))
    assert validation.ok, validation.error_lines()
    assert {s.content_type for s in validation.valid_stories} == {ContentType.KIDS, ContentType.DOCUMENTARY}


def test_tab_names_are_matched_ignoring_case(tmp_path):
    path = create_template(tmp_path / "s.xlsx", include_examples=True, documentary_sheet="documentarios")
    assert read_sheet(path, "Documentarios").worksheet == "documentarios"


# ---------------------------------------------------------------------------------------------- reading both tabs


def test_both_tabs_become_one_validated_list(xlsx_settings):
    settings = xlsx_settings([KIDS], [DOC])
    validation = load_validation(settings)
    assert validation.ok, validation.error_lines()
    by_id = {s.story_id: s for s in validation.valid_stories}
    assert by_id["001"].content_type is ContentType.KIDS
    doc = by_id["DOC001"]
    assert doc.content_type is ContentType.DOCUMENTARY
    assert (doc.hook, doc.key_facts, doc.audience) == (DOC["hook"], DOC["key_facts"], "família")
    assert {r.story_id: r.worksheet for r in validation.rows} == {"001": "Stories", "DOC001": DOCUMENTARY_SHEET_NAME}


def test_a_missing_documentary_tab_never_stops_the_kids_stories(xlsx_settings):
    settings = xlsx_settings([KIDS], doc_tab=None)
    tabs = read_tabs(settings)
    assert [t.missing for t in tabs] == [False, True]
    validation = load_validation(settings)
    assert validation.ok and [s.story_id for s in validation.valid_stories] == ["001"]
    assert validation.tab_warnings and DOCUMENTARY_SHEET_NAME in validation.tab_warnings[0]


def test_a_missing_kids_tab_is_still_an_error(project, tmp_path, monkeypatch):
    from openpyxl import Workbook

    path = tmp_path / "only_docs.xlsx"
    workbook = Workbook()
    workbook.active.title = DOCUMENTARY_SHEET_NAME
    workbook.save(path)
    monkeypatch.setenv("KSF_INPUT", str(path))
    with pytest.raises(WorksheetNotFound):
        read_tabs(make_settings(project))


def test_documentaries_can_be_switched_off(xlsx_settings):
    settings = xlsx_settings([KIDS], [DOC], overrides={"documentary": {"enabled": False}})
    assert [s.story_id for s in load_validation(settings).valid_stories] == ["001"]


# ---------------------------------------------------------------------------------------------- validation rules


def test_story_ids_are_unique_across_tabs_ignoring_case(xlsx_settings):
    # 'doc1' and 'DOC1' would share one output folder on Windows
    settings = xlsx_settings([{**KIDS, "story_id": "doc1"}], [{**DOC, "story_id": "DOC1"}])
    validation = load_validation(settings)
    bad = [r for r in validation.rows if not r.ok]
    assert [r.story_id for r in bad] == ["DOC1"]
    assert "already used on row 2 of Stories" in bad[0].errors[0]
    assert "unique across all tabs" in bad[0].errors[0]


def test_a_duplicate_inside_one_tab_is_reported_exactly_once(xlsx_settings):
    # Regression: merging the tabs must not flag the same duplicate twice
    settings = xlsx_settings([KIDS, {**KIDS, "title_seed": "outra"}], [DOC])
    duplicates = [r for r in load_validation(settings).rows if not r.ok]
    assert len(duplicates) == 1
    assert duplicates[0].errors == ["duplicate story_id (also on row 2)"]


def test_documentary_ages_are_not_capped_at_12_but_kids_ages_still_are(settings):
    doc = validate_row(SheetRow(2, dict(DOC)), settings, ContentType.DOCUMENTARY, DOCUMENTARY_SHEET_NAME)
    assert doc.ok, doc.errors
    kids = validate_row(SheetRow(2, {**KIDS, "age_max": 99}), settings)
    assert kids.errors == ["age_min/age_max must be between 0 and 12 (children's content)"]


def test_content_type_cell_must_match_its_tab(settings):
    wrong = validate_row(SheetRow(3, {**DOC, "content_type": "KIDS"}), settings, ContentType.DOCUMENTARY,
                         DOCUMENTARY_SHEET_NAME)
    assert any("does not match this tab" in e for e in wrong.errors)
    case_insensitive = validate_row(SheetRow(3, {**DOC, "content_type": "documentary"}), settings,
                                    ContentType.DOCUMENTARY)
    assert case_insensitive.ok


def test_defaults_and_warnings_follow_the_profile(settings):
    doc = validate_row(SheetRow(2, {**DOC, "music_mood": "", "key_facts": ""}), settings, ContentType.DOCUMENTARY)
    assert doc.story.music_mood == "documentary"
    assert any("key_facts is empty" in w for w in doc.warnings)
    kids = validate_row(SheetRow(2, {**KIDS, "music_mood": ""}), settings)
    assert kids.story.music_mood == "calm" and not any("key_facts" in w for w in kids.warnings)


def test_documentary_default_voice_counts_as_configured(project):
    # Real (non-mock) TTS: a documentary row may leave voice_id empty when documentary.voice_id is set
    settings = load_settings(root=project, mode="DEV", use_mocks=False, load_env_file=False,
                             overrides={"elevenlabs": {"voice_id": ""}, "documentary": {"voice_id": "narrator"}})
    doc = validate_row(SheetRow(2, {**DOC, "voice_id": ""}), settings, ContentType.DOCUMENTARY)
    kids = validate_row(SheetRow(2, {**KIDS, "voice_id": ""}), settings)
    assert doc.ok, doc.errors
    assert "voice_id is empty and no default ElevenLabs voice is configured" in kids.errors


def test_error_lines_name_the_documentary_tab_and_keep_the_kids_format(settings):
    rows = [SheetRow(2, {**KIDS, "age_min": "x"})]
    docs = [SheetRow(2, {**DOC, "age_min": "x"})]
    validation = validate_workbook([(ContentType.KIDS, SheetData(Path("s"), list(KIDS), rows)),
                                    (ContentType.DOCUMENTARY, SheetData(Path("s"), list(DOC), docs,
                                                                        worksheet=DOCUMENTARY_SHEET_NAME))], settings)
    lines = validation.error_lines()
    assert "row 2 (story_id=001): age_min must be an integer" in lines
    assert f"{DOCUMENTARY_SHEET_NAME} row 2 (story_id=DOC001): age_min must be an integer" in lines


# ---------------------------------------------------------------------------------------------- write-back routing


def test_statuses_are_written_back_to_each_storys_own_tab(xlsx_settings):
    from kids_story_factory.pipeline.context import ProductionContext
    from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

    settings = xlsx_settings([KIDS], [DOC])
    stories = {s.story_id: s for s in load_validation(settings).valid_stories}
    ctx = ProductionContext.build(settings)
    manifests = [ctx.store.create(stories[i], "1") for i in ("001", "DOC001")]
    assert [m.content_type for m in manifests] == [ContentType.KIDS, ContentType.DOCUMENTARY]
    assert PipelineOrchestrator(ctx).sync_sheet(manifests) is True

    path = Path(settings.paths.input)
    for tab, story_id in (("Stories", "001"), (DOCUMENTARY_SHEET_NAME, "DOC001")):
        data = read_sheet(path, tab)
        assert [r.story_id for r in data.rows] == [story_id]  # nothing leaked into the other tab
        assert data.rows[0].values["status"] == "PENDING"
        assert data.rows[0].values["manifest_path"].endswith(f"{story_id}.json")


def test_source_for_points_at_each_profiles_tab(settings):
    assert source_for(settings, ContentType.KIDS, "x.xlsx").worksheet == "Stories"
    assert source_for(settings, ContentType.DOCUMENTARY, "x.xlsx").worksheet == DOCUMENTARY_SHEET_NAME


# ---------------------------------------------------------------------------------------------- Google Sheets tabs


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class MultiTabSheets:
    """Fake Sheets API with several tabs; a values() range names its tab like the real API ('Tab'!A1)."""

    def __init__(self, tabs: dict[str, tuple[int, list[list]]]):
        self.tabs = tabs
        self.gets: list[str] = []

    def spreadsheets(self):
        outer = self

        def grid(rng: str) -> list[list]:
            title = rng.split("!")[0].strip("'")
            outer.gets.append(title)
            return outer.tabs[title][1]

        class Values:
            def get(self, **kw):
                return _Req(lambda: {"values": grid(kw["range"])})

        class Spreadsheets:
            def get(self, **kw):
                return _Req(lambda: {"sheets": [{"properties": {"title": t, "sheetId": sid,
                                                                "gridProperties": {"columnCount": 60}}}
                                                for t, (sid, _) in outer.tabs.items()]})

            def values(self):
                return Values()

        return Spreadsheets()


def _grid(rows: list[dict], columns: tuple[str, ...]) -> list[list]:
    return [list(columns), *[[r.get(c, "") for c in columns] for r in rows]]


def test_google_tabs_are_chosen_by_name_and_share_one_client(settings):
    fake = MultiTabSheets({"Stories": (1002045213, _grid([KIDS], REQUIRED_COLUMNS)),
                           "Documentarios": (931050241, _grid([DOC], DOCUMENTARY_TAB_COLUMNS))})
    kids = GoogleSheetSource(settings, URL, service=fake).read()
    doc = GoogleSheetSource(settings, URL, service=fake, worksheet="Documentarios").read()
    assert (kids.worksheet, doc.worksheet) == ("Stories", "Documentarios")
    assert kids.rows[0].story_id == "001" and doc.rows[0].story_id == "DOC001"


def test_the_url_gid_never_substitutes_a_missing_documentary_tab(settings):
    # The URL's #gid= is the kids tab: a missing documentary tab must not silently read the kids rows
    fake = MultiTabSheets({"Stories": (1002045213, _grid([KIDS], REQUIRED_COLUMNS))})
    with pytest.raises(WorksheetNotFound, match="documentary.worksheet"):
        GoogleSheetSource(settings, URL, service=fake, worksheet="Documentarios").read()


# ---------------------------------------------------------------------------------------------- database


_V1_STORIES = """CREATE TABLE stories (id INTEGER PRIMARY KEY AUTOINCREMENT, story_id TEXT NOT NULL UNIQUE, title TEXT,
    status TEXT NOT NULL, error_code TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT,
    completed_at TEXT, script_path TEXT, manifest_path TEXT, audio_path TEXT, thumbnail_path TEXT, video_path TEXT,
    youtube_video_id TEXT, youtube_url TEXT, error_message TEXT, retry_count INTEGER NOT NULL DEFAULT 0,
    estimated_cost REAL NOT NULL DEFAULT 0, input_hash TEXT)"""
_V1_ORIGINALITY = """CREATE TABLE originality_index (story_id TEXT PRIMARY KEY, title TEXT, logline TEXT, characters TEXT,
    structure TEXT, moral TEXT, fingerprint TEXT, updated_at TEXT NOT NULL)"""


def test_a_version_1_database_is_migrated_in_place_without_losing_rows(tmp_path):
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(_V1_STORIES + ";" + _V1_ORIGINALITY + ";"
                       "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                       "INSERT INTO schema_meta VALUES ('schema_version', '1');"
                       "INSERT INTO stories (story_id, title, status, created_at, updated_at) "
                       "VALUES ('005', 'Davi', 'PUBLISHED', 't', 't');"
                       "INSERT INTO originality_index VALUES ('005', 'Davi', 'l', '[]', '[]', 'm', '{}', 't');")
    conn.commit()
    conn.close()

    for _ in range(2):  # idempotent: opening twice must not fail
        db = Database(path)
        db.close()
    db = Database(path)
    assert db._query("SELECT value FROM schema_meta WHERE key='schema_version'")[0]["value"] == str(SCHEMA_VERSION)
    story = db.get_story("005")
    assert (story["title"], story["status"], story["content_type"]) == ("Davi", "PUBLISHED", "KIDS")
    assert db.list_originality(content_type="KIDS")[0]["story_id"] == "005"
    db.close()


def test_originality_compares_only_the_same_content_type(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    for story_id, kind in (("001", "KIDS"), ("DOC001", "DOCUMENTARY"), ("DOC002", "DOCUMENTARY")):
        db.upsert_originality(story_id, title=story_id, logline="l", characters=[], structure=[], moral="m",
                              fingerprint="{}", content_type=kind)
    assert [r["story_id"] for r in db.list_originality("DOC001", "DOCUMENTARY")] == ["DOC002"]
    assert [r["story_id"] for r in db.list_originality("DOC001", "KIDS")] == ["001"]
    assert len(db.list_originality("DOC001")) == 2  # unfiltered: every other story
    db.close()


def test_story_rows_record_their_content_type(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    db.upsert_story("DOC001", title="Lobo", status="PENDING", content_type="DOCUMENTARY")
    db.upsert_story("001", title="Lilo", status="PENDING")
    assert db.get_story("DOC001")["content_type"] == "DOCUMENTARY"
    assert db.get_story("001")["content_type"] == "KIDS"
    db.close()
