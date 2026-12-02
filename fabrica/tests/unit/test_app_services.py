"""Plain-language status, next actions and YouTube reconciliation for the operator app."""

from kids_story_factory.app import services
from kids_story_factory.app.jobs import Job
from kids_story_factory.database import Database
from kids_story_factory.models import Manifest, StoryStatus as S
from kids_story_factory.pipeline.checkpoints import ManifestStore
from kids_story_factory.spreadsheet.reader import SheetRow
from kids_story_factory.spreadsheet.validator import RowValidation
from tests.conftest import make_settings, story_input


def _manifest(status=S.PENDING, **youtube):
    m = Manifest(story_id="004", pipeline_version="1", prompt_version="1", status=status, title="A Estrela")
    for key, value in youtube.items():
        setattr(m.youtube, key, value)
    return m


def _row(ok=True, errors=None):
    row = RowValidation(row_number=5, story_id="004", errors=errors or [])
    if ok:
        row.story = story_input(story_id="004")
    return row


def _keys(actions):
    return [a.key for a in actions]


def test_new_invalid_and_skip_rows(project):
    settings = make_settings(project)
    new = services.friendly_status(_row(), None, None)
    assert new.key == "new" and _keys(services.available_actions(new, None, settings)) == ["produce"]
    invalid = services.friendly_status(_row(ok=False, errors=["duration_minutes must be between 5 and 12"]), None, None)
    assert invalid.key == "invalid" and "a duração precisa ficar entre 5 e 12 minutos" in invalid.explanation
    assert _keys(services.available_actions(invalid, None, settings)) == ["open_sheet"]
    skip_row = _row()
    skip_row.story = story_input(story_id="004", publication_status="SKIP")
    assert services.friendly_status(skip_row, None, None).key == "skip"


def test_active_job_wins_over_manifest_state(project):
    job = Job(id="j", action="produce", story_id="004", steps=[["generate"]], status="running")
    friendly = services.friendly_status(_row(), _manifest(S.AUDIO_GENERATED), job)
    assert friendly.key == "working" and friendly.label == "Produzindo o vídeo"
    queued = Job(id="k", action="produce", story_id="004", steps=[], status="queued")
    assert services.friendly_status(_row(), None, queued).label == "Na fila"


def test_review_approved_private_public_paths(project):
    settings = make_settings(project)
    review = services.friendly_status(_row(), _manifest(S.QUALITY_CHECKED), None)
    assert review.key == "review" and _keys(services.available_actions(review, None, settings)) == ["review"]
    approved_manifest = _manifest(S.QUALITY_CHECKED)
    approved_manifest.approval.approved = True
    approved = services.friendly_status(_row(), approved_manifest, None)
    actions = services.available_actions(approved, approved_manifest, settings)
    assert approved.key == "approved" and actions[0].key == "approve_upload"
    assert actions[0].options["privacy"] == "private"
    private = services.friendly_status(_row(), _manifest(S.PUBLISHED, video_id="v1", privacy_status="private"), None)
    assert private.key == "private"
    public = services.friendly_status(_row(), _manifest(S.PUBLISHED, video_id="v1", privacy_status="public"), None)
    assert public.key == "public" and public.color == "green"


def test_review_page_puts_the_decision_first(project):
    settings = make_settings(project)
    review_manifest = _manifest(S.QUALITY_CHECKED)
    friendly = services.friendly_status(_row(), review_manifest, None)
    view = services.StoryView("004", "A Estrela", _row(), None, review_manifest, None, friendly,
                              services.available_actions(friendly, review_manifest, settings))
    assert services.review_page_actions(view, settings)[0].key == "approve_upload"
    private_manifest = _manifest(S.PUBLISHED, video_id="v", privacy_status="private")
    friendly = services.friendly_status(_row(), private_manifest, None)
    view = services.StoryView("004", "A Estrela", _row(), None, private_manifest, None, friendly,
                              services.available_actions(friendly, private_manifest, settings))
    assert [a.key for a in services.review_page_actions(view, settings)] == ["publish", "open_youtube"]


def test_error_states_offer_the_right_recovery(project):
    settings = make_settings(project)
    safety = _manifest(S.BLOCKED)
    safety.error_code, safety.status_before_error = "SAFETY_BLOCKED", S.SCRIPT_GENERATED
    friendly = services.friendly_status(_row(), safety, None)
    assert friendly.key == "attention" and "segurança infantil" in friendly.explanation
    assert _keys(services.available_actions(friendly, safety, settings))[0] == "regenerate_script"

    quota = _manifest(S.RETRY_PENDING)
    quota.error_code, quota.status_before_error = "YOUTUBE_QUOTA_EXCEEDED", S.UPLOADING
    assert services.available_actions(services.friendly_status(_row(), quota, None), quota, settings)[0].key == "upload_again"

    voice = _manifest(S.RETRY_PENDING)
    voice.error_code, voice.status_before_error = "PROVIDER_ERROR", S.VISUAL_BIBLE_CREATED
    voice.error_message = "generate_audio: ElevenLabs TTS failed: quota_exceeded character limit"
    assert "caracteres de voz" in services.explain_error(voice)

    stuck = services.friendly_status(_row(), _manifest(S.IMAGES_GENERATED), None)
    actions = services.available_actions(stuck, None, settings, quota_problem="Faltam caracteres")
    assert stuck.key == "interrupted" and actions[0].key == "retry" and actions[0].disabled_reason


def test_production_progress_labels():
    assert services.production_progress(None) == (0.0, "Conferindo a planilha")
    progress, label = services.production_progress(_manifest(S.AUDIO_GENERATED))
    assert 0.5 < progress < 0.6 and label == "Desenhando as cenas"
    failed = _manifest(S.RETRY_PENDING)
    failed.status_before_error = S.IMAGES_GENERATED
    assert services.production_progress(failed)[1] == "Montando o vídeo"
    assert services.production_progress(_manifest(S.QUALITY_CHECKED)) == (1.0, "Pronto")


def test_production_checklist_marks_done_current_and_pending():
    items = services.production_checklist(_manifest(S.AUDIO_GENERATED), running=True)
    icons = [icon for icon, _ in items]
    assert icons[:5] == ["✅"] * 5 and icons[5] == "⏳" and set(icons[6:]) == {"⬜"}
    assert items[5][1] == "Desenhando as cenas…"
    assert "⏳" not in [i for i, _ in services.production_checklist(_manifest(S.AUDIO_GENERATED), running=False)]


def test_friendly_log_skips_started_lines():
    from kids_story_factory.app.pages import friendly_log

    log = ("12:01:36 INFO    [900] generate_story: stage started\n"
           "12:01:40 INFO    [900] generate_story: stage success -> SCRIPT_GENERATED\n"
           "12:02:00 INFO    [900] upload_youtube: upload 54%\n")
    assert friendly_log(log) == ["12:01:40  ✅ Escrevendo o roteiro", "📤 Enviando… 54%"]


def test_reconcile_adopts_changes_made_in_youtube_studio(project):
    settings = make_settings(project)
    store = ManifestStore(settings)
    db = Database(project / "db.sqlite")
    manifest = _manifest(S.PUBLISHED, video_id="VID1", privacy_status="private", processing_status="succeeded")
    store.save(manifest)
    untouched = Manifest(story_id="005", pipeline_version="1", prompt_version="1", status=S.PUBLISHED)
    untouched.youtube.video_id, untouched.youtube.privacy_status = "VID2", "public"
    store.save(untouched)
    changed = services.reconcile_youtube_state(settings, store, db, live={
        "VID1": {"privacy": "public", "processing": "succeeded"}, "VID2": {"privacy": "public"}})
    assert changed == ["004"]
    assert store.load("004").youtube.privacy_status == "public"
    assert db.get_upload("004")["privacy_status"] == "public"


def test_story_views_merge_sheet_manifests_and_quota(project):
    settings = make_settings(project)
    store = ManifestStore(settings)
    store.save(_manifest(S.PUBLISHED, video_id="V", privacy_status="public"))
    from kids_story_factory.spreadsheet.validator import SheetValidation

    new_row = RowValidation(row_number=6, story_id="006", story=story_input(story_id="006", title_seed="Nova"))
    validation = SheetValidation(missing_columns=[], rows=[_row(), new_row])
    invalid_row = RowValidation(row_number=7, story_id="007", errors=["theme is required"],
                                values={"story_id": "007", "title_seed": "A Baleia Cantora"})
    nameless_invalid = RowValidation(row_number=8, story_id="008", errors=["title_seed is required"])
    validation = SheetValidation(missing_columns=[], rows=[_row(), new_row, invalid_row, nameless_invalid])
    views = services.build_story_views(settings, validation, store, [], quota_remaining=100,
                                       estimate_chars={"006": 1300})
    by_id = {v.story_id: v for v in views}
    assert by_id["004"].friendly.key == "public"
    assert by_id["006"].friendly.key == "new" and by_id["006"].actions[0].disabled_reason
    assert by_id["007"].friendly.key == "invalid" and by_id["007"].title == "A Baleia Cantora"
    assert "a coluna “theme” está vazia" in by_id["007"].friendly.explanation
    assert by_id["008"].title == "História 008"
    assert services.group_counts(views) == {"public": 1, "new": 1, "invalid": 2}
    assert SheetRow  # imported type used by validator rows
