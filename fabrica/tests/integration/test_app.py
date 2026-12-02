"""Operator app: job queue + worker and every page rendered offline with Streamlit's AppTest."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from kids_story_factory.app import worker
from kids_story_factory.app.jobs import JobStore, build_steps
from kids_story_factory.models import StoryStatus as S
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator
from kids_story_factory.spreadsheet.reader import create_template
from tests.conftest import make_settings, story_input

STORIES_PAGE = "from kids_story_factory.app import pages\npages.stories()\n"


def test_build_steps_uses_cli_and_app_mode(project):
    settings = make_settings(project, mode="STAGING")
    steps = build_steps("approve_upload", "007", settings, {"privacy": "public", "operator": "Equipe"})
    assert steps[0][:3] == ["approve", "--story-id", "007"] and "Equipe" in steps[0]
    assert steps[1][0] == "upload" and "pipeline.enable_upload=true" in steps[1]
    assert steps[2][:5] == ["set-privacy", "--story-id", "007", "--privacy", "public"]
    assert build_steps("approve_upload", "007", settings, {"privacy": "private"})[-1][0] == "upload"
    assert build_steps("regenerate_script", "007", settings, {})[0][-2:] == ["--rewind-to", "VALIDATED"]
    assert "--set-on-youtube" in build_steps("redo_thumbnail", "007", settings, {"on_youtube": True})[0]
    with pytest.raises(KeyError):
        build_steps("delete_everything", "007", settings, {})


def test_enqueue_dedupes_and_cancels(project, monkeypatch):
    settings = make_settings(project)
    store = JobStore(settings)
    monkeypatch.setattr(store, "ensure_worker", lambda: False)
    first = store.enqueue("produce", "007")
    again = store.enqueue("produce", "007")
    assert first.id == again.id and len(store.active_jobs()) == 1
    other = store.enqueue("produce", "008")
    assert store.next_queued().id == first.id
    assert store.cancel(other.id) and store.load(other.id).status == "cancelled"
    assert not store.cancel(other.id)


def test_stale_running_job_is_recovered(project, monkeypatch):
    settings = make_settings(project)
    store = JobStore(settings)
    monkeypatch.setattr(store, "ensure_worker", lambda: False)
    job = store.enqueue("produce", "009")
    job.status = "running"
    store.save(job)
    store.recover_stale()  # no worker heartbeat -> interrupted
    recovered = store.load(job.id)
    assert recovered.status == "failed" and "interrompida" in recovered.message


def test_worker_runs_steps_and_records_failures(project, monkeypatch):
    monkeypatch.setenv("KSF_PROJECT_ROOT", str(project))
    monkeypatch.setenv("KSF_USE_MOCKS", "true")
    settings = make_settings(project)
    store = JobStore(settings)
    monkeypatch.setattr(store, "ensure_worker", lambda: False)
    ok = store.enqueue("sync_sheet", None)
    ok.steps = [["status"]]
    store.save(ok)
    worker.run_job(store, ok.id)
    done = store.load(ok.id)
    assert done.status == "done" and done.exit_code == 0 and "no stories processed yet" in done.log_tail()

    bad = store.enqueue("produce", "NOPE")
    bad.steps = [["approve", "--story-id", "NOPE"], ["status"]]
    store.save(bad)
    worker.run_job(store, bad.id)
    failed = store.load(bad.id)
    assert failed.status == "failed" and failed.current_step == 0 and failed.exit_code != 0


@pytest.fixture
def app_project(project, monkeypatch):
    sheet = create_template(project / "input" / "stories.xlsx", include_examples=False)
    workbook = load_workbook(sheet)
    ws = workbook["Stories"]
    headers = [c.value for c in ws[1]]
    for sid, title in (("010", "O Coelho Sonhador"), ("011", "A Tartaruga Viajante")):
        row = story_input(story_id=sid, title_seed=title, duration_minutes=6).model_dump()
        ws.append([row.get(h) for h in headers])
    workbook.save(sheet)
    # the app reads config/settings.yaml itself: run it as an installation with the cloud archive switched on
    # (with KSF_USE_MOCKS, "azure" becomes a folder in the cache; the shipped default is provider: none)
    shipped = (project / "config" / "settings.yaml").read_text(encoding="utf-8")
    cloud_on = shipped.replace("  provider: none  ", "  provider: azure  ", 1)
    assert cloud_on != shipped, "cloud.provider line not found in settings.yaml"
    (project / "config" / "settings.yaml").write_text(cloud_on, encoding="utf-8")
    monkeypatch.setenv("KSF_PROJECT_ROOT", str(project))
    monkeypatch.setenv("KSF_USE_MOCKS", "true")
    monkeypatch.setenv("KSF_INPUT", str(sheet))
    settings = make_settings(project, overrides={"paths": {"input": str(sheet)}, "story": {"min_duration_minutes": 5}})
    ctx = ProductionContext.build(settings)
    ctx.extra["input_path"] = str(sheet)
    PipelineOrchestrator(ctx).run_story(story_input(story_id="010", title_seed="O Coelho Sonhador", duration_minutes=6),
                                        until=S.SCRIPT_APPROVED)
    from kids_story_factory.app import ui

    ui.get_settings.clear()
    ui.read_sheet.clear()
    ui.sync_with_youtube.clear()
    monkeypatch.setattr(JobStore, "ensure_worker", lambda self: False)
    return project


def test_card_buttons_open_confirmation_dialogs(app_project: Path):
    """Clicks inside dialogs are verified in a real browser (AppTest reruns the page and closes dialogs)."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string(STORIES_PAGE, default_timeout=120)
    at.run()
    at.button(key="stories-011-produce").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any(b.label == "🎬 Começar" for b in at.button)
    assert any(m.label == "Custo estimado" for m in at.metric)


def test_approve_dialog_blocks_until_watched(app_project: Path):
    from streamlit.testing.v1 import AppTest

    settings = make_settings(app_project, overrides={"paths": {"input": str(app_project / "input" / "stories.xlsx")}})
    ctx = ProductionContext.build(settings)
    ctx.extra["input_path"] = str(app_project / "input" / "stories.xlsx")
    manifest = PipelineOrchestrator(ctx).run_story(
        story_input(story_id="010", title_seed="O Coelho Sonhador", duration_minutes=6))
    assert manifest.status is S.QUALITY_CHECKED, manifest.error_message

    review = AppTest.from_string("from kids_story_factory.app import pages\npages.review()\n", default_timeout=120)
    review.session_state["selected_story"] = "010"
    review.run()
    assert not review.exception, [e.value for e in review.exception]
    assert any("Passou em todas" in s.value for s in review.success)

    manifest.approval.approved = True
    ctx.store.save(manifest)
    cards = AppTest.from_string(STORIES_PAGE, default_timeout=120)
    cards.run()
    cards.button(key="stories-010-approve_upload").click().run()
    send = next(b for b in cards.button if b.label == "📤 Aprovar e enviar")
    assert send.disabled
    assert cards.radio[0].value == "private"


@pytest.mark.parametrize("page", ["home", "stories", "review", "production", "costs", "connections"])
def test_every_page_renders_offline(app_project: Path, page: str):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string(f"from kids_story_factory.app import pages\npages.{page}()\n", default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.title
    if page == "home":
        assert any("Novas na planilha" in e.label for e in at.expander)
    if page == "stories":
        labels = [b.label for b in at.button]
        assert "Produzir vídeo" in labels and "Continuar produção" in labels
    if page == "review":
        assert at.selectbox[0].value == "010"
