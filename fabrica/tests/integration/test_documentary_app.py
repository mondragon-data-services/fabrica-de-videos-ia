"""Operator app with both tabs: the operator switches between kids stories and documentaries and every page, button
and text follows the choice. Pages are rendered offline with Streamlit's AppTest."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from kids_story_factory.app import services
from kids_story_factory.app.jobs import JobStore, build_steps
from kids_story_factory.models import ContentType, Manifest
from kids_story_factory.models import StoryStatus as S
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator
from kids_story_factory.spreadsheet.reader import DOCUMENTARY_SHEET_NAME, create_template
from kids_story_factory.spreadsheet.validator import SheetValidation
from tests.conftest import documentary_input, make_settings, story_input

PAGES = ["home", "stories", "review", "production", "analytics", "costs", "connections"]
KIDS_ONLY_WORDS = ("crianças", "para dormir", "👶", "segurança infantil")


def _page(name: str) -> str:
    return f"from kids_story_factory.app import pages\npages.{name}()\n"


@pytest.fixture
def both_tabs(project, monkeypatch):
    sheet = create_template(project / "input" / "stories.xlsx", include_examples=False)
    workbook = load_workbook(sheet)
    rows = {"Stories": [story_input(story_id=i, title_seed=t, duration_minutes=6)
                        for i, t in (("010", "O Coelho Sonhador"), ("011", "A Tartaruga Viajante"))],
            DOCUMENTARY_SHEET_NAME: [documentary_input(story_id=i, title_seed=t, duration_minutes=6)
                                     for i, t in (("DOC01", "Do Lobo ao Border Collie"),
                                                  ("DOC02", "Por que o céu é azul?"),
                                                  ("DOC03", "A viagem das tartarugas"))]}
    for tab, stories in rows.items():
        headers = [c.value for c in workbook[tab][1]]
        for story in stories:
            data = story.model_dump(mode="json")
            workbook[tab].append([data.get(h) for h in headers])
    workbook.save(sheet)
    monkeypatch.setenv("KSF_PROJECT_ROOT", str(project))
    monkeypatch.setenv("KSF_USE_MOCKS", "true")
    monkeypatch.setenv("KSF_INPUT", str(sheet))
    settings = make_settings(project, overrides={"paths": {"input": str(sheet)}, "story": {"min_duration_minutes": 5}})
    ctx = ProductionContext.build(settings)
    ctx.extra["input_path"] = str(sheet)
    PipelineOrchestrator(ctx).run_story(documentary_input(story_id="DOC01", title_seed="Do Lobo ao Border Collie",
                                                          duration_minutes=6), until=S.SCRIPT_APPROVED)
    from kids_story_factory.app import ui

    ui.get_settings.clear()
    ui.read_sheet.clear()
    ui.sync_with_youtube.clear()
    monkeypatch.setattr(JobStore, "ensure_worker", lambda self: False)
    return project


def _run(script: str, content_type: str | None = None):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string(script, default_timeout=120)
    if content_type:
        at.session_state["content_type"] = content_type
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _texts(at) -> str:
    parts = [e.value for group in (at.title, at.subheader, at.markdown, at.caption, at.info, at.success, at.warning)
             for e in group]
    parts += [e.label for e in at.expander] + [e.label for e in at.button] + [m.label for m in at.metric]
    return "\n".join(str(p) for p in parts)


# ---------------------------------------------------------------------------------------------- the switch


def test_each_mode_lists_only_its_own_videos(both_tabs: Path):
    kids = _run(_page("stories"))
    documentaries = _run(_page("stories"), "DOCUMENTARY")
    kids_keys = {b.key for b in kids.button if b.key}
    doc_keys = {b.key for b in documentaries.button if b.key}
    assert any("-011-" in k for k in kids_keys)
    assert not any("DOC0" in k for k in kids_keys)
    assert any("-DOC02-" in k for k in doc_keys)
    assert not any("-010-" in k or "-011-" in k for k in doc_keys)
    assert "Documentários" in documentaries.title[0].value
    assert kids.title[0].value == "📚 Histórias"  # the kids page is exactly as before


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_in_documentary_mode_without_kids_wording(both_tabs: Path, page: str):
    at = _run(_page(page), "DOCUMENTARY")
    assert at.title
    text = _texts(at)
    leaked = [w for w in KIDS_ONLY_WORDS if w in text]
    assert not leaked, f"{page}: kids wording on the documentary screen: {leaked}"


@pytest.mark.parametrize("page", PAGES)
def test_every_page_still_renders_in_kids_mode(both_tabs: Path, page: str):
    assert _run(_page(page)).title


def test_home_in_documentary_mode_produces_only_documentaries(both_tabs: Path):
    at = _run(_page("home"), "DOCUMENTARY")
    button = next(b for b in at.button if b.key == "produce-all")
    assert "Produzir todos os 2 novos" in button.label
    button.click().run()
    assert not at.exception, [e.value for e in at.exception]
    settings = make_settings(both_tabs)
    job = next(j for j in JobStore(settings).active_jobs() if j.action == "produce_all")
    assert job.options["content_type"] == "DOCUMENTARY"
    assert job.steps == [["batch", "--mode", settings.app.production_mode, "--content-type", "DOCUMENTARY"]]


def test_review_page_shows_the_documentary_facts(both_tabs: Path):
    at = _run(_page("review"), "DOCUMENTARY")
    assert at.selectbox[0].value == "DOC01"
    assert at.selectbox[0].label == "Documentário"
    text = _texts(at)
    assert "Vídeo normal (não infantil)" in text
    assert "👶" not in text


def test_approve_dialog_says_the_documentary_goes_as_a_normal_video(both_tabs: Path):
    script = ("from kids_story_factory.app import ui\n"
              "data = ui.load_data()\n"
              "view = next(v for v in data.views if v.story_id == 'DOC01')\n"
              "ui.approve_dialog(data, view)\n")
    at = _run(script, "DOCUMENTARY")
    assert any("vídeo normal" in i.value for i in at.info)
    assert any("fatos, voz, imagens e capa" in c.label for c in at.checkbox)
    kids_script = script.replace("DOC01", "011").replace("ui.approve_dialog", "ui.approve_dialog")
    kids = _run(kids_script)
    assert any("conteúdo infantil" in i.value for i in kids.info)


CAT = "E o gato? Ele nunca foi domesticado de verdade."
CAT_NOTE = {"layer": "llm_review", "category": "accuracy", "severity": "review", "source": CAT,
            "detail": "Gatos foram domesticados, por outro caminho."}


def _with_fact_check(manifest: Manifest) -> Manifest:
    from kids_story_factory.models import QualityCheck

    blocked = {**CAT_NOTE, "severity": "block", "source": "outra frase"}
    moderation = {**CAT_NOTE, "layer": "moderation", "source": "o lobo abateu a presa"}
    manifest.quality.checks = [
        QualityCheck(check_type="script_safety", status="PASS", details={"findings": [CAT_NOTE, blocked]}),
        # The final gate re-checks the script: the same note must not be listed twice
        QualityCheck(check_type="content_safety", status="PASS", details={"findings": [CAT_NOTE, moderation]}),
        QualityCheck(check_type="video_validation", status="PASS", details={"findings": [CAT_NOTE]}),
    ]
    return manifest


def test_review_notes_are_the_reviewers_non_blocking_points_once():
    manifest = _with_fact_check(Manifest(story_id="DOC01", content_type=ContentType.DOCUMENTARY,
                                         pipeline_version="1", prompt_version="1"))
    assert services.review_notes(manifest) == [{"excerpt": CAT, "explanation": CAT_NOTE["detail"],
                                                "category": "accuracy"}]


def test_documentary_review_shows_the_fact_check_before_approval(both_tabs: Path):
    from kids_story_factory.pipeline.checkpoints import ManifestStore

    store = ManifestStore(make_settings(both_tabs))
    store.save(_with_fact_check(store.load("DOC01")))
    text = _texts(_run(_page("review"), "DOCUMENTARY"))
    assert "Antes de aprovar, confira 1 ponto que o verificador de fatos marcou" in text
    assert CAT in text
    assert CAT_NOTE["detail"] in text


# ---------------------------------------------------------------------------------------------- jobs


def test_produce_all_steps_carry_the_tab(project):
    settings = make_settings(project)
    assert build_steps("produce_all", None, settings, {}) == [["batch", "--mode", settings.app.production_mode]]
    assert build_steps("produce_all", None, settings, {"content_type": "DOCUMENTARY"})[0][-2:] == [
        "--content-type", "DOCUMENTARY"]


def test_produce_all_of_each_tab_are_separate_jobs(project, monkeypatch):
    store = JobStore(make_settings(project))
    monkeypatch.setattr(store, "ensure_worker", lambda: False)
    kids = store.enqueue("produce_all", None, content_type="KIDS")
    documentaries = store.enqueue("produce_all", None, content_type="DOCUMENTARY")
    again = store.enqueue("produce_all", None, content_type="DOCUMENTARY")
    assert kids.id != documentaries.id  # the kids batch must not swallow the documentary one
    assert again.id == documentaries.id  # but the same tab is still deduplicated


# ---------------------------------------------------------------------------------------------- services


def test_services_speak_documentary_where_the_kids_words_would_be_wrong():
    doc_steps = dict(services.production_steps(ContentType.DOCUMENTARY))
    assert doc_steps[S.SCRIPT_APPROVED] == "Conferindo o conteúdo"
    assert dict(services.production_steps(ContentType.KIDS))[S.SCRIPT_APPROVED] == "Verificando segurança infantil"
    assert services.quality_label("content_safety", ContentType.DOCUMENTARY) == "Conteúdo adequado ao público"
    assert services.quality_label("content_safety") == "Conteúdo seguro para crianças"
    assert services.quality_label("video_validation", ContentType.DOCUMENTARY) == "Vídeo Full HD que toca até o fim"

    doc = Manifest(story_id="DOC01", content_type=ContentType.DOCUMENTARY, pipeline_version="1", prompt_version="1",
                   error_code="SAFETY_BLOCKED")
    kids = doc.model_copy(update={"content_type": ContentType.KIDS})
    assert "infantil" not in services.explain_error(doc)
    assert "segurança infantil" in services.explain_error(kids)


def test_sheet_messages_are_translated_for_both_tabs():
    translate = services.translate_sheet_message
    assert translate("age_min/age_max must be between 0 and 12 (children's content)") == \
        "as idades precisam ficar entre 0 e 12 anos"
    # "between 0 and 12" must not swallow a documentary's "between 0 and 120"
    assert translate("age_min/age_max must be between 0 and 120") == "as idades precisam ficar entre 0 e 120 anos"
    assert "já é usado na linha 2 da aba Stories" in translate(
        "story_id 'DOC1' is already used on row 2 of Stories; every story_id must be unique across all tabs")


def test_friendly_log_uses_documentary_words():
    from kids_story_factory.app.pages import friendly_log

    log = "10:00:00 INFO    [DOC01] validate_story: stage success -> SCRIPT_APPROVED"
    assert friendly_log(log, ContentType.DOCUMENTARY) == ["10:00:00  ✅ Conferindo o conteúdo"]
    assert friendly_log(log) == ["10:00:00  ✅ Verificando segurança infantil"]


def test_sheet_link_opens_the_right_tab(project):
    from kids_story_factory.app.ui import sheet_url

    url = "https://docs.google.com/spreadsheets/d/1ExemploPlanilhaFicticia000000000/edit#gid=1002045213"
    settings = make_settings(project, overrides={"paths": {"input": url}})
    validation = SheetValidation(missing_columns=[], rows=[], tab_gids={"KIDS": 1002045213, "DOCUMENTARY": 931050241})
    assert sheet_url(settings, validation, ContentType.DOCUMENTARY).endswith("/edit#gid=931050241")
    assert sheet_url(settings, validation, ContentType.KIDS).endswith("/edit#gid=1002045213")
    assert sheet_url(settings) == url  # without tab ids: the configured link, as before
