from pathlib import Path

from kids_story_factory.models import ContentType
from kids_story_factory.spreadsheet.markdown import MarkdownFolderSource, parse_markdown
from kids_story_factory.spreadsheet.validator import validate_workbook


def _folder(settings) -> Path:
    folder = settings.path(settings.documentary.markdown_folder)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_free_brief_becomes_facts_and_structure(settings):
    folder = _folder(settings)
    (folder / "DOC004-carros.md").write_text("# Carros de corrida\nO motor gera 1000 cv.\n", encoding="utf-8")
    values = parse_markdown(folder / "DOC004-carros.md", settings)
    assert values["story_id"] == "DOC004"
    assert values["title_seed"] == "Carros de corrida"
    assert "1000 cv" in values["key_facts"] and "1000 cv" in values["narrative_structure"]


def test_sections_front_matter_and_briefing(settings):
    folder = _folder(settings)
    (folder / "a.md").write_text(
        "---\nstory_id: DOC009\ntitle: Aerodinâmica\nduration_minutes: 8\nvoice_id: v1\n---\n"
        "## Gancho\nUm carro cola no chão.\n## Fatos\nDownforce: 3 vezes o peso.\n"
        "## Gráficos\nSetas de pressão.\n## Briefing\nTexto livre.\n", encoding="utf-8")
    v = parse_markdown(folder / "a.md", settings)
    assert (v["story_id"], v["title_seed"], v["duration_minutes"], v["voice_id"]) == ("DOC009", "Aerodinâmica", 8, "v1")
    assert v["hook"] == "Um carro cola no chão."
    assert v["graphics_direction"] == "Setas de pressão."
    assert v["key_facts"].endswith("Texto livre.") and v["key_facts"].startswith("Downforce")


def test_files_become_valid_documentaries_and_status_stays_beside_them(settings):
    folder = _folder(settings)
    (folder / "DOC004-a.md").write_text("# A\nfatos: 1 2 3\n", encoding="utf-8")
    (folder / "_MODELO.md").write_text("# ignorado\n", encoding="utf-8")
    source = MarkdownFolderSource(settings)
    tabs = source.read()
    assert [t.worksheet for t in tabs] == ["DOC004-a.md"]
    validation = validate_workbook([(ContentType.DOCUMENTARY, t) for t in tabs], settings)
    # the voice check depends on the test settings, so only assert that no Markdown-specific field is missing
    assert not [e for e in validation.error_lines() if "required" in e], validation.error_lines()
    assert source.write_back({"DOC004": {"status": "READY_TO_UPLOAD", "video_path": "x.mp4", "junk": 1},
                              "OUTRO": {"status": "x"}})
    assert source.statuses() == {"DOC004": {"status": "READY_TO_UPLOAD", "video_path": "x.mp4"}}
    assert not (folder / "DOC004-a.md").read_text(encoding="utf-8").startswith("---")


def test_graphics_direction_changes_hash_only_when_filled(settings):
    from tests.conftest import documentary_input

    base = documentary_input()
    assert documentary_input(graphics_direction="").creative_hash() == base.creative_hash()
    assert documentary_input(graphics_direction="diagrama").creative_hash() != base.creative_hash()


def test_save_brief_numbers_and_refuses_duplicates(settings):
    import pytest

    from kids_story_factory.spreadsheet.markdown import MarkdownInputError, save_brief

    first = save_brief(settings, "Como funciona um carro de corrida", "Motor e pneus.", duration_minutes=9,
                       used_ids={"DOC001", "DOC003"})
    assert first.name == "DOC004-como-funciona-um-carro-de-corrida.md"
    values = parse_markdown(first, settings)
    assert (values["story_id"], values["duration_minutes"], values["key_facts"]) == ("DOC004", 9, "Motor e pneus.")
    assert save_brief(settings, "Outro", "Texto.", used_ids={"DOC001"}).name.startswith("DOC005-")
    with pytest.raises(MarkdownInputError):
        save_brief(settings, "Repetido", "Texto.", story_id="DOC004")
    with pytest.raises(MarkdownInputError):
        save_brief(settings, "Vazio", "   ")
