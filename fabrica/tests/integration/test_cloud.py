"""Cloud archive (cloud.py): videos LIVE in the cloud, not on this computer. What goes up, when the local file
is deleted (only after the cloud copy is checked identical), restore for the tasks that need the file, playback
straight from the cloud, the CLI and the app wiring.
Everything runs against the offline store (a folder in the cache); Azure itself is never called."""

import shutil
from pathlib import Path

import pytest

from kids_story_factory import cloud
from kids_story_factory.app import services
from kids_story_factory.app.jobs import ACTIONS, JobStore, build_steps
from kids_story_factory.app.worker import NEEDS_VIDEO, run_job
from kids_story_factory.cloud import Archive, CloudError, CloudStore, Item, MockCloudStore
from kids_story_factory.main import main
from kids_story_factory.standalone import StandaloneStore, instagram_errors
from kids_story_factory.utils import atomic_write_json
from tests.conftest import make_settings, requires_ffmpeg
from tests.integration.test_standalone import clip  # noqa: F401 - fixture

CLOUD = {"cloud": {"provider": "azure", "account_url": "https://example.invalid", "extra": [
    {"root": "clipes", "pattern": "*/renders/*.mp4", "prefix": "clipes"}]}}
KEEP = {"cloud": {**CLOUD["cloud"], "keep_local_videos": True}}
STORY_BLOBS = ("final_video.mp4", "thumbnail.png", "script.json", "manifest.json")


def _story(settings, story_id: str, content_type: str = "KIDS") -> Path:
    folder = settings.path(settings.paths.output) / "stories" / story_id
    for relative, payload in (("video/final_video.mp4", b"video-" + story_id.encode()), ("thumbnail/thumbnail.png", b"png"),
                              ("script.json", b"{}")):
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_bytes(payload)
    atomic_write_json(settings.path(settings.paths.manifests) / f"{story_id}.json",
                      {"story_id": story_id, "content_type": content_type})
    return folder


def test_offline_runs_never_reach_azure(project):
    settings = make_settings(project, CLOUD)
    assert settings.cloud.provider == "mock"  # use_mocks turns "azure" into the folder-backed store
    assert settings.cloud.keep_local_videos is False  # the rule: no video stays on this computer
    assert isinstance(cloud.build_cloud_store(settings), MockCloudStore)
    off = make_settings(project, {"cloud": {"provider": "none"}})
    assert cloud.build_cloud_store(off) is None and Archive(off).sync_all().summary().startswith("0 enviado")


def test_a_finished_video_goes_to_the_cloud_and_leaves_this_computer(project):
    settings = make_settings(project, CLOUD)
    kids, doc = _story(settings, "001"), _story(settings, "DOC001", "DOCUMENTARY")
    copy = settings.path(settings.paths.output) / "videos" / "001.mp4"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"video-001")
    cache = settings.path("cache/clips") / "abc.mp4"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"scene clip")
    archive = Archive(settings)
    assert len(archive.local_videos()) == 4

    report = archive.sync_all()
    assert report.ok and sorted(report.uploaded) == sorted(
        [f"historias/001/{n}" for n in STORY_BLOBS] + [f"documentarios/DOC001/{n}" for n in STORY_BLOBS])
    # only the VIDEO files left; cover, script and manifest are still here for the app
    assert sorted(report.removed) == ["documentarios/DOC001/final_video.mp4", "historias/001/final_video.mp4"]
    assert not (kids / "video" / "final_video.mp4").exists() and not (doc / "video" / "final_video.mp4").exists()
    assert (kids / "thumbnail" / "thumbnail.png").exists() and (kids / "script.json").exists()
    assert (archive.store.root / "historias/001/final_video.mp4").read_bytes() == b"video-001"

    status = cloud.status_of(settings, cloud.story_items(settings, "001"))
    assert status.saved and not status.local and status.video_blob == "historias/001/final_video.mp4"
    assert "Guardado na nuvem (4 arquivo(s)" in status.label
    assert cloud.story_ids(settings) == ["001", "DOC001"]  # still listed although the file is gone

    # copies and render caches: nothing there is the only copy of anything
    derived = archive.clear_derived()
    assert sorted(derived.removed) == ["001.mp4", "abc.mp4"] and archive.local_videos() == []

    again = archive.sync_all()
    assert again.ok and again.uploaded == [] and again.missing == [] and again.removed == []


def test_nothing_is_deleted_unless_the_cloud_copy_is_identical(project):
    settings = make_settings(project, CLOUD)
    folder = _story(settings, "001")
    video = folder / "video" / "final_video.mp4"

    class Corrupting(MockCloudStore):  # the upload "works" and reports the right size and hash, but what is
        def put(self, path, blob, sha256):  # noqa: ANN001, ANN201 - stored is not what was sent
            super().put(path, blob, sha256)
            if blob.endswith(".mp4"):
                self._file(blob).write_bytes(b"corrupted")  # same 9 bytes as the original "video-001"

        def head(self, blob):  # noqa: ANN001, ANN201 - the metadata still claims the original
            return {"size": 9, "sha256": cloud.sha256_of(video)} if blob.endswith(".mp4") else super().head(blob)

    report = Archive(settings, Corrupting(project / "cache" / "bad")).sync_story("001")
    assert report.removed == [] and video.read_bytes() == b"video-001"  # kept: the cloud copy could not be confirmed

    class Unreachable(MockCloudStore):
        def head(self, blob):  # noqa: ANN001, ANN201
            raise CloudError("sem conexão com o Azure (verifique a internet)")

    assert Archive(settings, Unreachable(project / "cache" / "off")).release(cloud.story_items(settings, "001")).removed == []
    assert video.exists()

    # the copy in output/videos is not the story's current video: it is not a copy, so it stays
    Archive(settings).sync_story("001")
    other = settings.path(settings.paths.output) / "videos" / "001.mp4"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"a different render")
    assert Archive(settings).clear_derived().removed == [] and other.exists()

    kept = make_settings(project, KEEP)  # the old behaviour is one setting away
    _story(kept, "002")
    assert Archive(kept).sync_story("002").removed == []
    assert (kept.path(kept.paths.output) / "stories" / "002" / "video" / "final_video.mp4").exists()


def test_a_new_render_replaces_the_cloud_copy(project):
    settings = make_settings(project, CLOUD)
    folder = _story(settings, "DOC001", "DOCUMENTARY")
    archive = Archive(settings)
    archive.sync_all()
    (folder / "video" / "final_video.mp4").write_bytes(b"a new, longer render")  # "Remontar o vídeo"
    assert not cloud.status_of(settings, cloud.story_items(settings, "DOC001")).saved  # the cloud copy is stale
    changed = archive.sync_all()
    assert changed.uploaded == ["documentarios/DOC001/final_video.mp4"] and changed.removed == changed.uploaded
    assert (archive.store.root / "documentarios/DOC001/final_video.mp4").read_bytes() == b"a new, longer render"


def test_a_file_already_in_the_cloud_is_recognised_without_the_local_index(project):
    settings = make_settings(project, KEEP)
    _story(settings, "001")
    Archive(settings).sync_all()
    settings.path(settings.cloud.index).unlink()  # e.g. another computer, or the index was lost
    report = Archive(settings).sync_all()
    assert report.uploaded == [] and len(report.skipped) == 4
    assert cloud.status_of(settings, cloud.story_items(settings, "001")).saved  # and the index is rebuilt


def test_extra_folders_and_missing_files(project):
    settings = make_settings(project, CLOUD)
    render = project / "clipes" / "meu-clipe" / "renders" / "Meu_Clipe.mp4"
    render.parent.mkdir(parents=True)
    render.write_bytes(b"clip")
    (project / "clipes" / "meu-clipe" / "assets").mkdir()
    source = project / "clipes" / "meu-clipe" / "assets" / "raw.mp4"
    source.write_bytes(b"not a finished video")
    assert [i.blob for i in cloud.extra_items(settings)] == ["clipes/meu-clipe/renders/Meu_Clipe.mp4"]

    folder = _story(settings, "002")
    (folder / "thumbnail" / "thumbnail.png").unlink()
    report = Archive(settings).sync_all()
    assert report.ok and report.missing == ["historias/002/thumbnail.png"]
    assert "clipes/meu-clipe/renders/Meu_Clipe.mp4" in report.uploaded and not render.exists()
    assert source.exists()  # outside the listed pattern: never touched


def test_restore_extra_brings_back_a_clip_that_left_the_disk(project):
    settings = make_settings(project, CLOUD)
    render = project / "clipes" / "meu-clipe" / "renders" / "Meu_Clipe.mp4"
    outro = project / "clipes" / "outro" / "renders" / "outro.mp4"
    for arquivo in (render, outro):
        arquivo.parent.mkdir(parents=True)
        arquivo.write_bytes(b"clip")
    archive = Archive(settings)
    archive.sync_all()
    assert not render.exists() and not outro.exists()
    assert archive.restore_extra("clipes/meu-clipe") == ["clipes/meu-clipe/renders/Meu_Clipe.mp4"]
    assert render.read_bytes() == b"clip" and not outro.exists()  # only the clip that was asked for
    assert archive.restore_extra("clipes/meu-clipe") == []
    with pytest.raises(CloudError, match="nada no acervo"):
        archive.restore_extra("clipes/nao-existe")


def test_restore_brings_the_video_back_for_a_task_and_it_leaves_again(project):
    settings = make_settings(project, CLOUD)
    folder = _story(settings, "003")
    archive = Archive(settings)
    archive.sync_all()
    video = folder / "video" / "final_video.mp4"
    assert not video.exists()
    assert archive.restore_story("003") == ["historias/003/final_video.mp4"]
    assert video.read_bytes() == b"video-003" and archive.restore_story("003") == []
    after = archive.sync_story("003")  # the task is over
    assert after.uploaded == [] and after.removed == ["historias/003/final_video.mp4"] and not video.exists()
    with pytest.raises(CloudError, match="desligado"):
        Archive(make_settings(project, {"cloud": {"provider": "none"}})).restore_story("003")


def test_a_failing_store_is_reported_per_file_and_stops_on_a_lost_login(project):
    settings = make_settings(project, CLOUD)
    folder = _story(settings, "001")

    class Broken(CloudStore):
        calls = 0

        def head(self, blob):  # noqa: ANN001, ANN201
            Broken.calls += 1
            raise CloudError("o login do Azure neste computador venceu ou não existe (rodar `az login`)")

        def put(self, path, blob, sha256):  # noqa: ANN001, ANN201
            raise AssertionError("never reached")

        def get(self, blob, destination):  # noqa: ANN001, ANN201
            raise AssertionError("never reached")

        def list(self, prefix):  # noqa: ANN001, ANN201
            raise CloudError("sem conexão com o Azure (verifique a internet)")

        def url(self, blob, minutes):  # noqa: ANN001, ANN201
            raise CloudError("sem conexão com o Azure (verifique a internet)")

        def digest(self, blob):  # noqa: ANN001, ANN201
            raise CloudError("sem conexão com o Azure (verifique a internet)")

    report = Archive(settings, Broken()).sync_story("001")
    assert not report.ok and list(report.failed) == ["historias/001/final_video.mp4"] and Broken.calls == 1
    assert report.removed == [] and (folder / "video" / "final_video.mp4").exists()  # the cloud failed: the video stays
    assert not cloud.status_of(settings, cloud.story_items(settings, "001")).saved
    assert services.cloud_pending(settings) == ["001"]


@requires_ffmpeg
def test_standalone_videos_live_in_the_cloud_and_stay_usable(project, clip):  # noqa: F811
    settings = make_settings(project, CLOUD)
    store = StandaloneStore(settings)
    record = store.create(clip, title="É dia de bolo")
    assert cloud.standalone_prefix(record) == f"avulsos/{record.id}/"
    report = Archive(settings).sync_standalone(record.id)
    assert report.ok and f"avulsos/{record.id}/video.mp4" in report.uploaded
    assert report.removed == [f"avulsos/{record.id}/video.mp4"] and not store.video_path(record).exists()
    assert (store.folder(record.id) / "record.json").exists()

    status = services.cloud_status(settings, record=record)
    assert status.saved and not status.local and services.cloud_pending(settings) == []
    assert services.cloud_local_videos(settings) == []
    # the app plays it from the cloud, and Instagram does not complain that the file is "missing"
    assert Path(services.cloud_video_url(settings, status.video_blob)).stat().st_size == record.size_bytes
    assert "o arquivo do vídeo não foi encontrado" not in instagram_errors(settings, store, record)
    assert "o arquivo do vídeo não foi encontrado" in instagram_errors(
        make_settings(project, {"cloud": {"provider": "none"}}), store, record)

    # the whole folder disappears: the record comes back first, then the files it names
    shutil.rmtree(store.folder(record.id))
    restored = Archive(settings).restore_standalone(record.id)
    assert f"avulsos/{record.id}/record.json" in restored and store.video_path(store.require(record.id)).exists()
    record.kind = "aula"
    assert cloud.standalone_prefix(record) == f"aulas/{record.id}/"


@requires_ffmpeg
def test_the_worker_brings_the_video_for_the_task_and_removes_it_after(project, clip, monkeypatch):  # noqa: F811
    """A task that reads the video: cloud-restore before, the task's own steps, cloud-sync after."""
    settings = make_settings(project, CLOUD)
    store = StandaloneStore(settings)
    record = store.create(clip, title="Vídeo")
    Archive(settings).sync_standalone(record.id)
    assert not store.video_path(record).exists()

    seen = []

    def fake_run(command, **kwargs):  # noqa: ANN001, ANN003, ANN202 - stands in for the CLI subprocess
        args = command[3:]
        present = store.video_path(record).exists()
        seen.append((args[0], present))
        if args[0] == "cloud-restore":
            Archive(settings).restore_standalone(record.id)
        if args[0] == "cloud-sync":
            Archive(settings).sync_all()

        class Done:
            returncode = 0

        return Done()

    monkeypatch.setattr("kids_story_factory.app.worker.subprocess.run", fake_run)
    jobs = JobStore(settings)
    job = jobs.enqueue("standalone_upload_again", record.id, operator="Equipe")
    run_job(jobs, job.id)
    assert jobs.load(job.id).status == "done"
    assert seen == [("cloud-restore", False), ("standalone-upload", True), ("cloud-sync", True)]
    assert not store.video_path(record).exists()  # and it is gone again
    assert "standalone_instagram" in NEEDS_VIDEO and "approve_upload" in NEEDS_VIDEO and "publish" not in NEEDS_VIDEO

    seen.clear()
    run_job(jobs, jobs.enqueue("standalone_public", record.id, operator="Equipe").id)  # does not read the file
    assert [name for name, _ in seen] == ["standalone-privacy", "cloud-sync"]
    seen.clear()
    run_job(jobs, jobs.enqueue("cloud_sync", None, operator="Equipe").id)  # the cloud task itself: no extra steps
    assert [name for name, _ in seen] == ["cloud-sync"]


def test_cli_and_app_actions(project, capsys, monkeypatch):
    settings = make_settings(project, CLOUD)
    folder = _story(settings, "001")
    monkeypatch.setattr("kids_story_factory.main._settings", lambda args: settings)

    assert main(["cloud-sync", "--soft"]) == 0
    out = capsys.readouterr().out
    assert "4 enviado(s)" in out and "1 vídeo(s) tirado(s) deste computador" in out
    assert main(["cloud-status"]) == 0
    out = capsys.readouterr().out
    assert "001: saved (4 files)" in out and "video files on this computer: 0" in out
    assert main(["cloud-restore", "--story-id", "001"]) == 0 and "1 file(s) restored" in capsys.readouterr().out
    assert (folder / "video" / "final_video.mp4").exists()
    assert main(["cloud-status"]) == 0 and "[video on this computer]" in capsys.readouterr().out
    assert main(["cloud-restore", "--story-id", "NOPE", "--soft"]) == 0

    assert ACTIONS["cloud_sync"].label == "Guardar tudo na nuvem agora"
    assert build_steps("cloud_sync", None, settings, {}) == [["cloud-sync"]]
    assert build_steps("cloud_restore", "DOC001", settings, {}) == [["cloud-restore", "--story-id", "DOC001"]]
    assert build_steps("cloud_restore", "AV004", settings, {}) == [["cloud-restore", "--standalone-id", "AV004"]]
    assert services.cloud_status(make_settings(project, {"cloud": {"provider": "none"}}), story_id="001") is None
    assert Item("a/b.mp4", Path("b.mp4")).blob == "a/b.mp4" and cloud.is_video(Path("x.MOV")) and not cloud.is_video(Path("x.png"))


def test_a_video_replaced_under_the_same_name_does_not_play_from_the_browsers_old_copy(monkeypatch):
    """The AV id keeps its name in the cloud when its video is replaced, and Azure sends no cache headers: the link the
    app plays from carries the date of the last upload, so the browser asks for the new file."""
    from kids_story_factory.app import pages

    monkeypatch.setattr(pages.ui, "get_settings", lambda: None)
    monkeypatch.setattr(pages.services, "cloud_video_url",
                        lambda settings, blob, name="": f"https://st.blob.core.windows.net/videos/{blob}?sv=2024&sig=abc")
    pages._cloud_url.clear()
    old = pages._cloud_url("avulsos/AV023/video.mp4", "2026-10-22T21:25:31Z")
    new = pages._cloud_url("avulsos/AV023/video.mp4", "2026-10-22T23:56:40Z")
    assert old != new and old.startswith("https://st.blob.core.windows.net/videos/avulsos/AV023/video.mp4?sv=2024&sig=abc&v=")
    assert new.endswith("&v=2026-10-22T23%3A56%3A40Z")  # the signature part is untouched; only an extra parameter is added
    assert pages._cloud_url("avulsos/AV023/video.mp4") == "https://st.blob.core.windows.net/videos/avulsos/AV023/video.mp4?sv=2024&sig=abc"

    # the offline store hands out a file path, not a signed link: nothing is appended
    monkeypatch.setattr(pages.services, "cloud_video_url", lambda settings, blob, name="": "C:/cache/mock_cloud/video.mp4")
    pages._cloud_url.clear()
    assert pages._cloud_url("avulsos/AV023/video.mp4", "2026-10-22T23:56:40Z") == "C:/cache/mock_cloud/video.mp4"
    pages._cloud_url.clear()
