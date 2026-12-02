"""Markdown input: one .md file in a folder = one documentary (same rules as a row of the Documentarios tab).

The operator pastes a prompt/brief into `<documentary.markdown_folder>/<name>.md`; this module turns each file into
a `SheetData` with a single row, so validation, generation, the app and the pipeline do not care where it came from.

File format (everything is optional except the text itself):

    ---
    story_id: DOC004            # default: the leading letters+digits of the file name, else the sanitized name
    title: Como funciona a energia solar
    duration_minutes: 10
    language: pt-BR
    voice_id: ...               # any column of the sheet works here (youtube_title, visual_style, music_mood, ...)
    ---
    # Title (used when the front matter has none)

    ## Gancho                   -> hook
    ## Estrutura                -> narrative_structure
    ## Fatos                    -> key_facts (the only source of numbers for on-screen graphics)
    ## Direção visual           -> visual_direction
    ## Gráficos                 -> graphics_direction (which diagrams / motion graphics to draw)
    ## Público                  -> audience
    ## Briefing                -> the free brief (a prompt pasted from ChatGPT). Text before the first section
                                   counts as briefing too. It becomes the producer facts and, when there is no
                                   "Estrutura" section, the narrative structure as well
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger
from kids_story_factory.spreadsheet.reader import (
    DOCUMENTARY_COLUMNS,
    GENERATED_COLUMNS,
    OPTIONAL_COLUMNS,
    REQUIRED_COLUMNS,
    SheetData,
    SheetRow,
    normalize_header,
)
from kids_story_factory.utils import atomic_write_json, read_json, strip_accents

logger = get_logger(__name__)

STATUS_FILE = "estado.json"
FRONT_MATTER = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$", re.MULTILINE)
ID_PREFIX = re.compile(r"^([A-Za-z]+\d+)")
SAFE_ID = re.compile(r"[^A-Za-z0-9_.-]+")

# Heading (accent- and case-insensitive) -> column
SECTION_ALIASES: dict[str, str] = {
    "gancho": "hook", "hook": "hook", "abertura": "hook",
    "estrutura": "narrative_structure", "estrutura narrativa": "narrative_structure",
    "narrativa": "narrative_structure", "narrative structure": "narrative_structure", "roteiro": "narrative_structure",
    "fatos": "key_facts", "fatos verificados": "key_facts", "dados": "key_facts", "key facts": "key_facts",
    "facts": "key_facts",
    "direcao visual": "visual_direction", "visual": "visual_direction", "visual direction": "visual_direction",
    "imagens": "visual_direction",
    "graficos": "graphics_direction", "motion graphics": "graphics_direction", "diagramas": "graphics_direction",
    "graphics": "graphics_direction", "animacoes": "graphics_direction",
    "briefing": "_brief", "brief": "_brief", "prompt": "_brief", "ideia": "_brief", "pedido": "_brief",
    "publico": "audience", "audiencia": "audience", "audience": "audience",
}
KNOWN_COLUMNS = set(REQUIRED_COLUMNS) | set(OPTIONAL_COLUMNS) | set(DOCUMENTARY_COLUMNS) | {"graphics_direction"}


class MarkdownInputError(ValueError):
    pass


def split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    match = FRONT_MATTER.match(text)
    if not match:
        return {}, text.lstrip("﻿")
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise MarkdownInputError(f"front matter inválido: {exc}") from exc
    if not isinstance(meta, dict):
        raise MarkdownInputError("o front matter precisa ser uma lista de chave: valor")
    return {normalize_header(k): v for k, v in meta.items()}, text[match.end():]


def _split_sections(body: str) -> tuple[str, dict[str, str], str]:
    """(title from the first H1, {column: text}, leftover text). A heading only opens a section when it is a known
    alias; every other heading stays inside the text it belongs to."""
    matches = list(HEADING.finditer(body))
    title = ""
    sections: dict[str, list[str]] = {}
    leftover: list[str] = []
    cursor, current = 0, ""

    def push(chunk: str) -> None:
        chunk = chunk.strip("\r\n")
        if not chunk.strip():
            return
        (sections.setdefault(current, []) if current else leftover).append(chunk)

    for match in matches:
        level, text = len(match.group(1)), match.group(2).strip()
        alias = SECTION_ALIASES.get(re.sub(r"[^a-z ]", "", strip_accents(text).lower()).strip())
        is_title = level == 1 and not title and alias is None and not current and not "".join(leftover).strip() \
            and not body[:match.start()].strip()
        if alias is None and not is_title:
            continue
        push(body[cursor:match.start()])
        cursor = match.end()
        if is_title:
            title, current = text, ""
        else:
            current = alias
    push(body[cursor:])
    leftover += sections.pop("_brief", [])
    return title, {k: "\n\n".join(v).strip() for k, v in sections.items()}, "\n\n".join(leftover).strip()


def story_id_for(path: Path, meta: dict[str, Any]) -> str:
    declared = str(meta.get("story_id") or meta.get("id") or "").strip()
    if declared:
        return declared
    prefix = ID_PREFIX.match(path.stem)
    return (prefix.group(1) if prefix else SAFE_ID.sub("-", path.stem).strip("-"))[:64]


def parse_markdown(path: Path, settings: Settings) -> dict[str, Any]:
    """The row values (sheet columns) described by one .md file."""
    meta, body = split_front_matter(path.read_text(encoding="utf-8"))
    h1, sections, leftover = _split_sections(body)
    title = str(meta.get("title") or meta.get("title_seed") or h1 or path.stem).strip()
    values: dict[str, Any] = {k: v for k, v in meta.items() if k in KNOWN_COLUMNS and v not in (None, "")}
    values["story_id"] = story_id_for(path, meta)
    values["title_seed"] = title
    for column, text in sections.items():
        values.setdefault(column, text)
    if leftover:
        # A brief pasted as free text: it is the facts to respect and, without a structure section, the structure
        values["key_facts"] = "\n\n".join(x for x in (str(values.get("key_facts") or ""), leftover) if x)
        values.setdefault("narrative_structure", leftover)
    # The documentary rules ask for these on every row; a Markdown file only needs a title
    values.setdefault("theme", title)
    values.setdefault("protagonist", title)
    values.setdefault("setting", "o mundo real, do dia a dia até os bastidores")
    values.setdefault("moral", "entender de verdade como a coisa funciona")
    values.setdefault("age_min", 0)
    values.setdefault("age_max", 120)
    values.setdefault("duration_minutes", 10)
    values.setdefault("language", settings.story.default_language)
    values.setdefault("publication_status", "PENDING")
    values["content_type"] = "DOCUMENTARY"
    return values


class MarkdownFolderSource:
    """The folder of .md briefs and the status file next to them (write-back never touches the operator's files)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.folder = settings.path(settings.documentary.markdown_folder)

    @property
    def status_path(self) -> Path:
        return self.folder / STATUS_FILE

    def files(self) -> list[Path]:
        if not self.folder.is_dir():
            return []
        return sorted((p for p in self.folder.glob("*.md")
                       if p.is_file() and not p.name.startswith(("_", ".")) and p.stem.lower() != "readme"),
                      key=lambda p: p.name.lower())

    def read(self) -> list[SheetData]:
        """One SheetData (one row) per file, named after the file so validation errors say which file is wrong."""
        results: list[SheetData] = []
        for path in self.files():
            try:
                values = parse_markdown(path, self.settings)
            except (MarkdownInputError, OSError, UnicodeDecodeError) as exc:
                logger.warning("markdown '%s' ignored: %s", path.name, exc)
                values = {"story_id": story_id_for(path, {}), "title_seed": "", "_erro_leitura": str(exc)}
            headers = list(dict.fromkeys([*REQUIRED_COLUMNS, *DOCUMENTARY_COLUMNS, "graphics_direction", *values]))
            results.append(SheetData(path=path, headers=headers, worksheet=path.name,
                                     rows=[SheetRow(row_number=1, values=values)]))
        return results

    def statuses(self) -> dict[str, dict[str, Any]]:
        try:
            data = read_json(self.status_path)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def write_back(self, updates: dict[str, dict[str, Any]]) -> bool:
        """Record the generated columns of the stories that come from this folder (others are skipped)."""
        own = {sid: v for sid, v in updates.items() if sid.casefold() in self.known_ids()}
        if not own:
            return True
        try:
            state = self.statuses()
            for sid, fields in own.items():
                state.setdefault(sid, {}).update({k: v for k, v in fields.items()
                                                  if k in GENERATED_COLUMNS or k == "publication_status"})
            atomic_write_json(self.status_path, state)
            return True
        except OSError as exc:
            logger.warning("markdown status write-back skipped: %s", exc)
            return False

    def known_ids(self) -> set[str]:
        ids: set[str] = set()
        for path in self.files():
            try:
                meta, _ = split_front_matter(path.read_text(encoding="utf-8"))
            except (MarkdownInputError, OSError, UnicodeDecodeError):
                meta = {}
            ids.add(story_id_for(path, meta).casefold())
        return ids


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", strip_accents(text).lower()).strip("-")
    return slug[:40].strip("-") or "roteiro"


def next_story_id(settings: Settings, used_ids: set[str] | frozenset[str] = frozenset(), prefix: str = "DOC") -> str:
    """The first PREFIXnnn nobody uses yet, looking at the sheet's ids (`used_ids`) and at the .md files."""
    taken = {i.casefold() for i in used_ids} | MarkdownFolderSource(settings).known_ids()
    numbers = [int(m.group(1)) for i in taken if (m := re.fullmatch(rf"{prefix.lower()}(\d+)", i))]
    return f"{prefix}{max(numbers, default=0) + 1:03d}"


def save_brief(settings: Settings, title: str, text: str, *, story_id: str = "", duration_minutes: float | None = None,
               used_ids: set[str] | frozenset[str] = frozenset()) -> Path:
    """Write a pasted brief as a new .md file (the app's "Salvar" button). A text that already carries its own
    front matter is kept as it is; otherwise the title, id and duration go into a new one."""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise MarkdownInputError("cole o texto do roteiro antes de salvar")
    meta, body = split_front_matter(text)
    h1, _, _ = _split_sections(body)
    title = (title or str(meta.get("title") or meta.get("title_seed") or h1)).strip()
    if not title:
        raise MarkdownInputError("dê um título ao documentário")
    source = MarkdownFolderSource(settings)
    source.folder.mkdir(parents=True, exist_ok=True)
    story_id = (story_id or str(meta.get("story_id") or meta.get("id") or "")).strip() \
        or next_story_id(settings, used_ids)
    if story_id.casefold() in {i.casefold() for i in used_ids} | source.known_ids():
        raise MarkdownInputError(f"o número {story_id} já está em uso; escolha outro")
    if not meta:
        header: dict[str, Any] = {"story_id": story_id, "title": title}
        if duration_minutes:
            header["duration_minutes"] = duration_minutes
        text = "---\n" + yaml.safe_dump(header, allow_unicode=True, sort_keys=False) + "---\n\n" + body.strip()
    path = source.folder / f"{SAFE_ID.sub('-', story_id)}-{_slug(title)}.md"
    path.write_text(text + "\n", encoding="utf-8")
    return path
