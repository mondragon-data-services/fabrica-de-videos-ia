"""XLSX input: read the `Stories` sheet, write generated columns back, create a template."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from kids_story_factory.logging_config import get_logger

SHEET_NAME = "Stories"

REQUIRED_COLUMNS: tuple[str, ...] = (
    "story_id",
    "title_seed",
    "theme",
    "age_min",
    "age_max",
    "duration_minutes",
    "protagonist",
    "supporting_characters",
    "setting",
    "moral",
    "language",
    "voice_id",
    "visual_style",
    "music_mood",
    "publication_status",
    "scheduled_at",
)

# Documentary tab only: creative direction for the documentary prompts (all optional; see validator.py)
DOCUMENTARY_COLUMNS: tuple[str, ...] = (
    "content_type",
    "audience",
    "hook",
    "narrative_structure",
    "key_facts",
    "visual_direction",
)

OPTIONAL_COLUMNS: tuple[str, ...] = (
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "youtube_category_id",
    "youtube_playlist_id",
    "youtube_privacy",
    "youtube_language",
    "approval_mode",
)

GENERATED_COLUMNS: tuple[str, ...] = (
    "status",
    "started_at",
    "completed_at",
    "script_path",
    "manifest_path",
    "audio_path",
    "thumbnail_path",
    "video_path",
    "youtube_video_id",
    "youtube_url",
    "error_message",
    "retry_count",
    "estimated_cost",
)

logger = get_logger(__name__)


def normalize_header(value: Any) -> str:
    return str(value or "").strip().lower().replace(" ", "_").replace("-", "_")


@dataclass
class SheetRow:
    row_number: int
    values: dict[str, Any] = field(default_factory=dict)

    @property
    def story_id(self) -> str:
        return normalize_cell(self.values.get("story_id"))


@dataclass
class SheetData:
    path: Path
    headers: list[str]
    rows: list[SheetRow]
    # The tab the rows came from ("row 2" exists in every tab)
    worksheet: str = SHEET_NAME
    # Google Sheets tab id (the URL's #gid=), so the app can open the right tab; None for .xlsx
    sheet_gid: int | None = None

    def missing_required_columns(self) -> list[str]:
        return [c for c in REQUIRED_COLUMNS if c not in self.headers]


class SheetNotFound(ValueError):
    """The workbook has no tab with that name."""


def normalize_cell(value: Any) -> str:
    """Spreadsheet cells come as str/int/float/datetime/None; story ids like 1 must become '001'-safe strings."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value).strip()


def _find_sheet(workbook: Any, sheet_name: str) -> str | None:
    """Exact name first, then case-insensitive (Google Sheets matches tabs the same way)."""
    if sheet_name in workbook.sheetnames:
        return sheet_name
    wanted = sheet_name.strip().lower()
    return next((name for name in workbook.sheetnames if name.strip().lower() == wanted), None)


def read_sheet(path: Path, sheet_name: str = SHEET_NAME) -> SheetData:
    if not path.exists():
        raise FileNotFoundError(f"input spreadsheet not found: {path}")
    workbook = load_workbook(path, data_only=True, read_only=True)
    try:
        found = _find_sheet(workbook, sheet_name)
        if found is None:
            raise SheetNotFound(f"{path.name}: sheet '{sheet_name}' not found (found: {workbook.sheetnames})")
        sheet = workbook[found]
        iterator = sheet.iter_rows(values_only=True)
        try:
            header_row = next(iterator)
        except StopIteration as exc:
            raise ValueError(f"{path.name}: sheet '{found}' is empty") from exc
        headers = [normalize_header(h) for h in header_row]
        rows: list[SheetRow] = []
        for index, raw in enumerate(iterator, start=2):
            if raw is None or all(cell in (None, "") for cell in raw):
                continue
            values = {headers[i]: raw[i] for i in range(min(len(headers), len(raw))) if headers[i]}
            rows.append(SheetRow(row_number=index, values=values))
        return SheetData(path=path, headers=[h for h in headers if h], rows=rows, worksheet=found)
    finally:
        workbook.close()


def _ensure_generated_headers(sheet: Any) -> list[str]:
    """Header row of `sheet`, appending (green, bold) every generated column it does not have yet."""
    headers = [normalize_header(c.value) for c in sheet[1]]
    for column in GENERATED_COLUMNS:
        if column not in headers:
            headers.append(column)
            cell = sheet.cell(row=1, column=len(headers), value=column)
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="E2EFDA")
    return headers


def write_back(path: Path, updates: dict[str, dict[str, Any]], sheet_name: str = SHEET_NAME) -> bool:
    """Update generated columns for rows keyed by story_id. Returns False if the file is locked (e.g. open in Excel)."""
    if not updates:
        return True
    try:
        workbook = load_workbook(path)
    except (PermissionError, OSError) as exc:
        logger.warning("spreadsheet write-back skipped (cannot open): %s", exc)
        return False
    try:
        found = _find_sheet(workbook, sheet_name)
        if found is None:
            logger.warning("spreadsheet write-back skipped: sheet '%s' not found", sheet_name)
            return False
        sheet = workbook[found]
        column_index = {name: idx + 1 for idx, name in enumerate(_ensure_generated_headers(sheet))}
        story_col = column_index.get("story_id")
        if story_col is None:
            return False
        for row in range(2, sheet.max_row + 1):
            story_id = normalize_cell(sheet.cell(row=row, column=story_col).value)
            if story_id in updates:
                for key, value in updates[story_id].items():
                    if key in column_index and (key in GENERATED_COLUMNS or key == "publication_status"):
                        sheet.cell(row=row, column=column_index[key], value=value)
        workbook.save(path)
        return True
    except PermissionError as exc:
        logger.warning("spreadsheet write-back skipped (file locked): %s", exc)
        return False
    finally:
        workbook.close()


EXAMPLE_ROWS: list[dict[str, Any]] = [
    {
        "story_id": "001",
        "title_seed": "Lilo e a Estrela Perdida",
        "theme": "amizade e coragem",
        "age_min": 4,
        "age_max": 6,
        "duration_minutes": 8,
        "protagonist": "Lilo, uma coelhinha branca curiosa com uma mochila azul",
        "supporting_characters": "Tuco, um vaga-lume tímido; Dona Coruja, sábia e gentil",
        "setting": "uma floresta encantada ao anoitecer",
        "moral": "pedir ajuda e ajudar os amigos nos torna mais corajosos",
        "language": "pt-BR",
        "voice_id": "",
        "visual_style": "cinematic_3d_storybook",
        "music_mood": "calm",
        "publication_status": "PENDING",
        "scheduled_at": None,
    },
    {
        "story_id": "002",
        "title_seed": "O Ursinho que Queria Tocar a Lua",
        "theme": "paciência e imaginação",
        "age_min": 3,
        "age_max": 5,
        "duration_minutes": 6,
        "protagonist": "Bento, um ursinho marrom com cachecol amarelo",
        "supporting_characters": "Mimi, uma raposinha brincalhona",
        "setting": "um vale de colinas macias sob um céu estrelado",
        "moral": "grandes sonhos crescem com paciência e amizade",
        "language": "pt-BR",
        "voice_id": "",
        "visual_style": "watercolor_picture_book",
        "music_mood": "dreamy",
        "publication_status": "PENDING",
        "scheduled_at": None,
    },
]


DOCUMENTARY_SHEET_NAME = "Documentarios"

# Column order of the documentary tab: its own creative columns sit next to the ones they refine
DOCUMENTARY_TAB_COLUMNS: tuple[str, ...] = (
    "story_id", "content_type", "title_seed", "theme", "audience", "age_min", "age_max", "duration_minutes",
    "protagonist", "supporting_characters", "setting", "moral", "hook", "narrative_structure", "key_facts",
    "visual_direction", "language", "voice_id", "visual_style", "music_mood", "publication_status", "scheduled_at",
    *OPTIONAL_COLUMNS,
)

DOCUMENTARY_EXAMPLE_ROWS: list[dict[str, Any]] = [
    {
        "story_id": "DOC001",
        "content_type": "DOCUMENTARY",
        "title_seed": "Do Lobo ao Border Collie",
        "theme": "evolução dos canídeos e domesticação do cão, explicada com ciência e história",
        "audience": "família: a partir de 9 anos, adolescentes e adultos (não é vídeo infantil)",
        "age_min": 9,
        "age_max": 99,
        "duration_minutes": 10,
        "protagonist": "Nina, uma Border Collie adulta realista, pelagem preta e branca; o fio condutor visual",
        "supporting_characters": "Hesperocyon, pequeno canídeo de 40 milhões de anos; um lobo-cinzento da Era do Gelo",
        "setting": "florestas do Eoceno, estepe gelada da Era do Gelo, colinas da Escócia",
        "moral": "o que transformou o lobo em amigo não foi a força, foi a confiança",
        "hook": "Close no olho de Nina encarando as ovelhas: 'Esse olhar tem milhões de anos.'",
        "narrative_structure": "Gancho; a árvore da família; a Era do Gelo; a domesticação; o Border Collie; volta a Nina",
        "key_facts": "FATOS: Hesperocyon, cerca de 40 milhões de anos, América do Norte. EVITAR: dizer que o cão "
                     "descende do lobo-guará.",
        "visual_direction": "pintura digital semi-realista de história natural, anatomia correta",
        "language": "pt-BR",
        "visual_style": "documentary_natural_history",
        "music_mood": "documentary",
        "publication_status": "PENDING",
        "youtube_category_id": "27",
        "youtube_privacy": "private",
        "approval_mode": "HUMAN_APPROVAL",
    },
]


def _write_tab(sheet: Any, headers: list[str], fills: dict[str, str], rows: list[dict[str, Any]]) -> None:
    for index, name in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=index, value=name)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor=fills[name])
        cell.alignment = Alignment(horizontal="center")
        sheet.column_dimensions[get_column_letter(index)].width = max(14, min(40, len(name) + 6))
    sheet.freeze_panes = "B2"
    for row_index, row in enumerate(rows, start=2):
        for col_index, name in enumerate(headers, start=1):
            if name in row and row[name] is not None:
                cell = sheet.cell(row=row_index, column=col_index, value=row[name])
                if name == "story_id":
                    cell.number_format = "@"


def create_template(path: Path, include_examples: bool = True,
                    documentary_sheet: str | None = DOCUMENTARY_SHEET_NAME) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_NAME
    fills = {
        **dict.fromkeys(REQUIRED_COLUMNS, "DDEBF7"),
        **dict.fromkeys(OPTIONAL_COLUMNS, "FFF2CC"),
        **dict.fromkeys(GENERATED_COLUMNS, "E2EFDA"),
        **dict.fromkeys(DOCUMENTARY_COLUMNS, "EADCF8"),
    }
    _write_tab(sheet, [*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS, *GENERATED_COLUMNS], fills,
               EXAMPLE_ROWS if include_examples else [])
    if documentary_sheet:
        _write_tab(workbook.create_sheet(documentary_sheet), [*DOCUMENTARY_TAB_COLUMNS, *GENERATED_COLUMNS], fills,
                   DOCUMENTARY_EXAMPLE_ROWS if include_examples else [])

    help_sheet = workbook.create_sheet("Help")
    help_rows = [
        ("Column group", "Meaning"),
        ("Blue columns", "Required input for each video"),
        ("Yellow columns", "Optional YouTube metadata overrides / approval_mode (AUTO | HUMAN_APPROVAL)"),
        ("Green columns", "Written by the pipeline — do not edit"),
        ("publication_status", "PENDING = process; PRIVATE/PUBLISHED = desired final visibility; SKIP = ignore row"),
        ("visual_style", "Preset key from config/styles.yaml or free-text art direction"),
        ("music_mood", "Mood matched against assets/music/library.json (e.g. calm, dreamy, playful)"),
        ("scheduled_at", "Optional ISO datetime (UTC) for scheduled publication; requires private upload"),
        ("Documentarios tab", "Documentaries (NOT made for kids): same columns plus the purple ones — audience, hook, "
                              "narrative_structure, key_facts (facts to use + an EVITAR list) and visual_direction. "
                              "story_id must be unique across BOTH tabs (e.g. DOC001)."),
    ]
    for row in help_rows:
        help_sheet.append(row)
    help_sheet.column_dimensions["A"].width = 22
    help_sheet.column_dimensions["B"].width = 100
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path
