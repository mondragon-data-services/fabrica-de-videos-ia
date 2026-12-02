"""Vídeo avulso: registering a finished video, the upload guarantees (approval, private first, no duplicates,
crash recovery) and the app page — all offline with the mock YouTube channel."""

import json
import subprocess
from pathlib import Path

import pytest

from kids_story_factory.app.jobs import JobStore, build_steps
from kids_story_factory.main import main
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.standalone import (StandaloneError, StandaloneStore, api_body, approve, set_privacy,
                                           upload)
from kids_story_factory.video.ffmpeg import resolve_tools
from tests.conftest import make_settings
from tests.integration.test_app import app_project  # noqa: F401 - fixture

UPLOAD = {"pipeline": {"enable_upload": True}}


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "incoming" / "corrida.mp4"
    path.parent.mkdir()
    subprocess.run([resolve_tools().ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-pix_fmt", "yuv420p", "-shortest",
                    str(path)], check=True)
    return path


@pytest.fixture
def thumb(tmp_path: Path) -> Path:
    from PIL import Image

    path = tmp_path / "incoming" / "capa.png"
    Image.new("RGB", (1920, 1080), (200, 30, 30)).save(path)
    return path


def _channel(settings) -> dict:
    return json.loads((settings.path(settings.paths.cache) / "mock_youtube_channel.json").read_text(encoding="utf-8"))


def test_register_copies_probes_and_validates(project, clip, thumb):
    store = StandaloneStore(make_settings(project))
    record = store.create(clip, title="  Um dia na   Fórmula Vee ", description="Piracicaba", tags=["corrida", " "],
                          category_id="17", thumbnail=thumb, by="Equipe")
    assert record.id == "AV001" and store.next_id() == "AV002"
    assert record.title == "Um dia na Fórmula Vee" and record.tags == ["corrida"]
    assert (record.width, record.height) == (320, 180) and 1.5 < record.duration_seconds < 2.5
    assert clip.exists() and store.video_path(record).exists()  # copied, original untouched
    cover = store.thumbnail_path(record)
    assert cover is not None and cover.suffix == ".jpg" and cover.stat().st_size < 2 * 1024 * 1024
    assert record.marker in api_body(record, "private")["snippet"]["description"]
    assert api_body(record, "private")["status"]["selfDeclaredMadeForKids"] is False
    assert store.load("AV001") == record and [r.id for r in store.list()] == ["AV001"]
    with pytest.raises(StandaloneError, match="título"):
        store.create(clip, title="   ")
    with pytest.raises(StandaloneError, match="formato"):
        store.create(thumb, title="não é vídeo")
    store.delete("AV001")
    assert store.load("AV001") is None


def test_upload_is_guarded_private_first_and_never_duplicated(project, clip):
    dev = make_settings(project, overrides=UPLOAD)
    store = StandaloneStore(dev)
    record = store.create(clip, title="Fórmula Vee")
    with pytest.raises(StandaloneError, match="DEV mode"):
        upload(ProductionContext.build(dev), store, record.id)

    settings = make_settings(project, overrides=UPLOAD, mode="STAGING")
    ctx = ProductionContext.build(settings)
    store = StandaloneStore(settings)
    with pytest.raises(StandaloneError, match="approval pending"):
        upload(ctx, store, record.id)
    approve(store, record.id, by="Equipe")
    uploaded = upload(ctx, store, record.id)
    assert uploaded.video_id and uploaded.privacy_status == "private" and uploaded.upload_state == "UPLOADED"
    assert ctx.db.get_upload("avulso:AV001")["video_id"] == uploaded.video_id
    again = upload(ctx, store, record.id)
    assert again.video_id == uploaded.video_id and len(_channel(settings)["videos"]) == 1

    with pytest.raises(StandaloneError):
        set_privacy(ctx, store, record.id, "everyone", by="Equipe")
    public = set_privacy(ctx, store, record.id, "public", by="Equipe")
    assert public.privacy_status == "public"
    assert _channel(settings)["videos"][uploaded.video_id]["privacy"] == "public"


def test_interrupted_upload_recovers_the_video_by_marker(project, clip):
    settings = make_settings(project, overrides=UPLOAD, mode="STAGING")
    ctx = ProductionContext.build(settings)
    store = StandaloneStore(settings)
    record = approve(store, store.create(clip, title="Fórmula Vee").id, by="Equipe")
    # the upload reached YouTube but the process died before saving the id
    result = ctx.providers.youtube.upload_video(store.video_path(record), api_body(record, "private"),
                                                chunk_size_bytes=1 << 20)
    record.upload_state = "UPLOADING"
    store.save(record)
    recovered = upload(ctx, store, record.id)
    assert recovered.video_id == result.video_id and len(_channel(settings)["videos"]) == 1


def test_modified_file_blocks_the_upload(project, clip):
    settings = make_settings(project, overrides=UPLOAD, mode="STAGING")
    store = StandaloneStore(settings)
    record = approve(store, store.create(clip, title="Fórmula Vee").id, by="Equipe")
    store.video_path(record).write_bytes(b"not the approved video")
    with pytest.raises(StandaloneError, match="modified"):
        upload(ProductionContext.build(settings), store, record.id)


def test_app_steps_and_cli(project, clip, monkeypatch):
    settings = make_settings(project, mode="STAGING")
    steps = build_steps("standalone_upload", "AV001", settings, {"privacy": "unlisted", "operator": "Equipe"})
    assert steps[0][:3] == ["standalone-approve", "--standalone-id", "AV001"]
    assert steps[1][0] == "standalone-upload" and "pipeline.enable_upload=true" in steps[1]
    assert steps[2][:5] == ["standalone-privacy", "--standalone-id", "AV001", "--privacy", "unlisted"]
    assert len(build_steps("standalone_upload", "AV001", settings, {"privacy": "private"})) == 2
    assert build_steps("standalone_public", "AV001", settings, {})[0][4] == "public"

    monkeypatch.setenv("KSF_PROJECT_ROOT", str(project))
    assert main(["standalone-add", "--mock", "--file", str(clip), "--title", "Fórmula Vee", "--category", "17",
                 "--tags", "corrida,piracicaba", "--by", "Equipe"]) == 0
    assert main(["standalone-approve", "--mock", "--standalone-id", "AV001", "--by", "Equipe"]) == 0
    assert main(["standalone-upload", "--mock", "--standalone-id", "AV001", "--mode", "STAGING",
                 "--set", "pipeline.enable_upload=true"]) == 0
    assert main(["standalone-privacy", "--mock", "--standalone-id", "AV001", "--privacy", "unlisted",
                 "--mode", "PRODUCTION"]) == 0
    record = StandaloneStore(settings).load("AV001")
    assert record.privacy_status == "unlisted" and record.tags == ["corrida", "piracicaba"]


def test_standalone_page_review_then_youtube(app_project: Path, clip):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    page = "from kids_story_factory.app import pages\npages.standalone()\n"
    empty = AppTest.from_string(page, default_timeout=120)
    empty.run()
    assert not empty.exception, [e.value for e in empty.exception]
    assert any(b.label == "💾 Salvar para revisar" for b in empty.button)

    settings = make_settings(app_project)
    store = StandaloneStore(settings)
    record = store.create(clip, title="Um dia na Fórmula Vee")
    at = AppTest.from_string(page, default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    at.button(key="av-AV001-standalone_upload").click().run()
    send = next(b for b in at.button if b.label == "📤 Aprovar e enviar")
    assert send.disabled  # stays blocked until "assisti ao vídeo" is ticked
    assert [o for o in at.radio[-1].options][:1] == ["🔒 Privado — confiro no YouTube antes (recomendado)"]

    record.video_id, record.url, record.privacy_status = "MOCK1", "https://www.youtube.com/watch?v=MOCK1", "private"
    record.upload_state, record.approved = "UPLOADED", True
    store.save(record)
    at = AppTest.from_string(page, default_timeout=120)
    at.run()
    labels = [b.label for b in at.button]
    assert "Publicar para todos" in labels and "Deixar só com link" in labels and "Deixar privado" not in labels
    at.button(key="av-AV001-standalone_unlisted").click().run()
    assert not at.exception, [e.value for e in at.exception]
    job = JobStore(settings).active_for("AV001", "standalone_unlisted")
    assert job is not None and job.steps[0][0] == "standalone-privacy"


def _lesson(root: Path, clip: Path, thumb: Path, chapters: list | None = None) -> Path:
    folder = root / "2026-09-29_SQLServer-RAG"
    package = folder / "edit" / "publicar"
    package.mkdir(parents=True)
    (package / "aula.mp4").write_bytes(clip.read_bytes())
    (package / "capa.png").write_bytes(thumb.read_bytes())
    (package / "legendas.pt-BR.srt").write_text("1\n00:00:00,000 --> 00:00:01,500\nOlá!\n", encoding="utf-8")
    meta = {"title": "SQL Server 2022: embeddings e RAG", "description": "Aula prática.", "tags": ["sql server"],
            "chapters": chapters if chapters is not None else [
                {"start": "00:00", "title": "Introdução"}, {"start": 0.6, "title": "Embeddings"}]}
    (package / "youtube.json").write_text(json.dumps(meta), encoding="utf-8")
    (root / "2026-09-30_em-edicao").mkdir()
    return folder


def test_lesson_package_is_referenced_with_chapters_footer_and_playlist(project, tmp_path, clip, thumb):
    from kids_story_factory.standalone import import_lesson, parse_timestamp, scan_lessons

    root = tmp_path / "Aulas"
    lessons = {"lessons": {"root": str(root), "playlist_id": "PLaulas", "default_tags": ["Sua Marca"],
                           "description_footer": "Inscreva-se!"}}
    settings = make_settings(project, overrides={**UPLOAD, **lessons}, mode="STAGING")
    store = StandaloneStore(settings)
    folder = _lesson(root, clip, thumb)
    found = {f.name: f for f in scan_lessons(settings, store)}
    assert found["2026-09-29_SQLServer-RAG"].package is not None and found["2026-09-30_em-edicao"].package is None

    # 2 s clip: chapters must be >= 10 s and at least 3 -> the package is refused with a plain reason
    with pytest.raises(StandaloneError, match="3 capítulos"):
        import_lesson(settings, store, folder)
    meta_path = folder / "edit" / "publicar" / "youtube.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["chapters"] = []
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    record = import_lesson(settings, store, folder, by="Equipe")
    assert record.kind == "aula" and record.category_id == "28" and record.tags == ["sql server", "Sua Marca"]
    assert Path(record.video_file).is_absolute() and not (store.folder(record.id) / "video.mp4").exists()
    assert import_lesson(settings, store, folder).id == record.id  # never imported twice
    assert scan_lessons(settings, store)[1].record_id == record.id
    body = api_body(record, "private")["snippet"]["description"]
    assert body.startswith("Aula prática.") and "Inscreva-se!" in body and body.endswith(record.marker)
    assert parse_timestamp("1:02:03") == 3723 and parse_timestamp("01:25") == 85

    ctx = ProductionContext.build(settings)
    approve(store, record.id, by="Equipe")
    uploaded = upload(ctx, store, record.id)
    assert uploaded.playlist_added and _channel(settings)["videos"][uploaded.video_id]["playlists"] == ["PLaulas"]
    assert uploaded.captions_set and _channel(settings)["videos"][uploaded.video_id]["captions"] == ["pt-BR"]
    assert folder.joinpath("edit", "publicar", "aula.mp4").exists()  # referenced file untouched


def test_chapters_follow_youtube_rules():
    from kids_story_factory.standalone import Chapter, StandaloneVideo, chapter_errors, full_description

    ok = StandaloneVideo(id="AV009", title="Aula", duration_seconds=600, marker="ksf:x",
                         chapters=[Chapter(start=0, title="Introdução"), Chapter(start=85, title="Embeddings"),
                                   Chapter(start=3723, title="RAG")])
    assert chapter_errors(ok.model_copy(update={"duration_seconds": 4000})) == []
    assert "Capítulos:\n00:00 Introdução\n01:25 Embeddings\n1:02:03 RAG" in full_description(ok)
    late = ok.model_copy(update={"chapters": [Chapter(start=5, title="A"), Chapter(start=60, title="B"),
                                              Chapter(start=120, title="C")]})
    assert any("00:00" in e for e in chapter_errors(late))
    short = ok.model_copy(update={"chapters": [Chapter(start=0, title="A"), Chapter(start=5, title="B"),
                                               Chapter(start=120, title="C")]})
    assert any("10 segundos" in e for e in chapter_errors(short))


def test_lessons_page_imports_a_finished_package(app_project: Path, tmp_path, clip, thumb, monkeypatch):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    from kids_story_factory.app import ui

    root = tmp_path / "Aulas"
    _lesson(root, clip, thumb, chapters=[])
    settings = make_settings(app_project, overrides={"lessons": {"root": str(root)}})
    monkeypatch.setattr(ui, "get_settings", lambda: settings)
    page = "from kids_story_factory.app import pages\npages.lessons()\n"
    at = AppTest.from_string(page, default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Em edição" in s.value for s in at.subheader)
    at.button(key="lesson-import-2026-09-29_SQLServer-RAG").click().run()
    assert not at.exception, [e.value for e in at.exception]
    records = StandaloneStore(settings).list()
    assert [r.kind for r in records] == ["aula"]
    at = AppTest.from_string(page, default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any(b.label == "Aprovar e enviar ao YouTube" for b in at.button)
    assert not any("Prontas para revisar" in s.value for s in at.subheader)  # imported: no longer pending
    avulso = AppTest.from_string("from kids_story_factory.app import pages\npages.standalone()\n", default_timeout=120)
    avulso.run()
    assert not any(b.label == "Aprovar e enviar ao YouTube" for b in avulso.button)  # lessons stay on their page


def test_every_standalone_video_invites_to_subscribe_and_like(project, clip):
    """User rule: every video invites viewers to like and subscribe (one-off videos: end of the description)."""
    settings = make_settings(project)
    assert "inscreva" in settings.app.standalone_footer.lower() and "like" in settings.app.standalone_footer.lower()
    record = StandaloneStore(settings).create(clip, title="Fórmula Vee", description="Um dia de piloto.",
                                              footer=settings.app.standalone_footer)
    body = api_body(record, "private")["snippet"]["description"]
    assert body.index("Um dia de piloto.") < body.index("inscreva") < body.index(record.marker)
