"""Baixar do YouTube end to end, offline: the download with yt-dlp replaced by a stand-in that leaves real (tiny) media
files behind, the library record, the cloud archive (sent, removed from this computer, brought back), the two
commands, the queued task and the page. Nothing here touches YouTube; the real thing was run by hand."""

import subprocess
import sys
import types
from pathlib import Path

import pytest

from kids_story_factory import cloud, downloads
from kids_story_factory.app import services
from kids_story_factory.app.jobs import ACTIONS, JobStore, build_steps
from kids_story_factory.app.worker import run_job
from kids_story_factory.cloud import Archive
from kids_story_factory.downloads import DownloadError, DownloadStore, QualityOption, VideoInfo
from kids_story_factory.main import main
from kids_story_factory.video.ffmpeg import resolve_tools
from tests.conftest import make_settings, requires_ffmpeg
from tests.integration.test_app import app_project  # noqa: F401 - fixture
from tests.integration.test_standalone import clip  # noqa: F401 - fixture

VIDEO_ID = "aqz-KE-bpKQ"
LINK = f"https://www.youtube.com/watch?v={VIDEO_ID}"
CLOUD = {"cloud": {"provider": "azure", "account_url": "https://example.invalid"}}
INFO = {"id": VIDEO_ID, "title": "Big Buck Bunny", "uploader": "Blender", "duration": 2.0, "thumbnail": "",
        "license": "Creative Commons Attribution license (reuse allowed)",
        "requested_formats": [{"filesize": 1000}, {"filesize": 500}]}


class FakeDownloadError(Exception):
    """yt_dlp.utils.DownloadError"""


class FakeYoutubeDL:
    """Stands in for yt_dlp.YoutubeDL: answers the lookup and leaves in the folder what yt-dlp leaves — the final
    file and loose parts — after reporting progress."""

    media: Path  # the real clip every download "fetches"
    audio: Path
    fail_with: str | None = None
    live = False
    created: list["FakeYoutubeDL"] = []

    def __init__(self, options):
        self.options = options
        FakeYoutubeDL.created.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        assert url == LINK  # always the canonical link, never what was pasted
        if FakeYoutubeDL.fail_with:
            raise FakeDownloadError(FakeYoutubeDL.fail_with)
        return {**INFO, "is_live": True} if FakeYoutubeDL.live else dict(INFO)

    def process_ie_result(self, info, download=True):
        folder = Path(self.options["outtmpl"]).parent
        for done, total in ((300, 1500), (1500, 1500)):
            for hook in self.options["progress_hooks"]:
                hook({"status": "downloading", "filename": str(folder / "video.f137.mp4"), "downloaded_bytes": done,
                      "total_bytes": total})
        sound_only = bool(self.options.get("postprocessors"))
        target = folder / ("audio.mp3" if sound_only else "video.mp4")
        target.write_bytes((FakeYoutubeDL.audio if sound_only else FakeYoutubeDL.media).read_bytes())
        (folder / "video.f137.mp4.part").write_bytes(b"loose part")
        return info


@pytest.fixture
def fake_ytdlp(monkeypatch, clip, tmp_path):  # noqa: F811
    tools = resolve_tools()
    tone = tmp_path / "tone.wav"  # real sound, named .mp3 below: ffprobe goes by the content
    subprocess.run([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", str(tone)], check=True)
    FakeYoutubeDL.media, FakeYoutubeDL.audio, FakeYoutubeDL.created = clip, tone, []
    FakeYoutubeDL.fail_with, FakeYoutubeDL.live = None, False
    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    module.utils = types.SimpleNamespace(DownloadError=FakeDownloadError)
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    return FakeYoutubeDL


@requires_ffmpeg
def test_a_video_is_saved_registered_and_not_downloaded_twice(project, fake_ytdlp):
    settings = make_settings(project)
    store = DownloadStore(settings)
    reported: list[float] = []

    record, new = downloads.download(settings, store, f"{LINK}&list=PLxyz&t=9", height=720, by="Equipe", report=reported.append)
    assert new and record.id == "YT001" and record.video_id == VIDEO_ID and record.url == LINK
    assert (record.title, record.channel, record.kind) == ("Big Buck Bunny", "Blender", "video")
    assert (record.width, record.height, record.quality, record.requested_height) == (320, 180, "180p", 720)
    assert record.license.startswith("Creative Commons") and record.created_by == "Equipe"
    assert record.size_bytes == store.media_path(record).stat().st_size and len(record.file_hash) == 64
    assert record.duration_seconds == pytest.approx(2.0, abs=0.3)
    assert sorted(p.name for p in store.folder("YT001").iterdir()) == ["record.json", "video.mp4"]  # the loose part is gone
    assert store.load("YT001") == record and reported[-1] == 1.0

    options = fake_ytdlp.created[-1].options  # what was asked of yt-dlp
    assert options["format"] == downloads.format_selector(720) and options["merge_output_format"] == "mp4"
    assert options["noplaylist"] is True and options["ffmpeg_location"]
    assert set(options["js_runtimes"]) == {"deno", "node"}  # YouTube's speed challenge needs one of them

    calls = len(fake_ytdlp.created)
    again, new = downloads.download(settings, store, LINK, height=720)
    assert not new and again.id == "YT001" and len(fake_ytdlp.created) == calls  # nothing was fetched
    other, new = downloads.download(settings, store, LINK, height=360)  # another quality is another download
    assert new and other.id == "YT002"


@requires_ffmpeg
def test_only_the_sound_is_saved_as_mp3(project, fake_ytdlp):
    settings = make_settings(project)
    store = DownloadStore(settings)
    record, new = downloads.download(settings, store, LINK, height=None)
    assert new and (record.kind, record.quality, record.media_file, record.requested_height) == ("audio", "MP3", "audio.mp3", 0)
    assert record.height == 0 and record.duration_seconds > 1
    options = fake_ytdlp.created[-1].options
    assert options["format"] == downloads.AUDIO_SELECTOR and options["postprocessors"][0]["preferredcodec"] == "mp3"
    assert "merge_output_format" not in options
    assert record.save_name == "Big Buck Bunny [MP3].mp3"


@requires_ffmpeg
def test_a_failed_download_leaves_nothing_behind_and_says_why(project, fake_ytdlp):
    settings = make_settings(project)
    store = DownloadStore(settings)
    fake_ytdlp.fail_with = "ERROR: [youtube] aqz-KE-bpKQ: Private video. Sign in if you've been granted access"
    with pytest.raises(DownloadError, match="é privado"):
        downloads.download(settings, store, LINK, height=720)
    assert store.list() == [] and not store.folder("YT001").exists()

    fake_ytdlp.fail_with, fake_ytdlp.live = None, True
    with pytest.raises(DownloadError, match="ao vivo"):  # a stream that has not ended is refused after the lookup
        downloads.download(settings, store, LINK, height=720)
    assert not store.folder("YT001").exists()

    with pytest.raises(DownloadError, match="não é do YouTube"):
        downloads.download(settings, store, "https://vimeo.com/1", height=720)


@requires_ffmpeg
def test_the_cover_is_a_small_jpeg_and_never_blocks_the_video(project, fake_ytdlp, monkeypatch):
    import io

    from PIL import Image

    png = io.BytesIO()
    Image.new("RGB", (1280, 720), (10, 80, 160)).save(png, "PNG")
    served = types.SimpleNamespace(content=png.getvalue(), raise_for_status=lambda: None)
    monkeypatch.setattr("requests.get", lambda url, timeout: served)
    monkeypatch.setitem(INFO, "thumbnail", "https://i.ytimg.com/vi/x/maxresdefault.jpg")
    settings = make_settings(project)
    store = DownloadStore(settings)

    record, _ = downloads.download(settings, store, LINK, height=720)
    cover = store.thumbnail_path(record)
    assert record.thumbnail_file == "thumbnail.jpg" and cover.exists()
    with Image.open(cover) as image:
        assert image.format == "JPEG" and image.size == (640, 360)

    def broken(url, timeout):
        raise OSError("sem rede")

    monkeypatch.setattr("requests.get", broken)
    other, new = downloads.download(settings, store, LINK, height=360)
    assert new and other.thumbnail_file is None and store.media_path(other).exists()


@requires_ffmpeg
def test_downloads_live_in_the_cloud_like_every_other_video(project, fake_ytdlp):
    settings = make_settings(project, CLOUD)
    store = DownloadStore(settings)
    video, _ = downloads.download(settings, store, LINK, height=720)
    sound, _ = downloads.download(settings, store, LINK, height=None)
    archive = Archive(settings)
    assert [p.name for p in archive.local_videos()] == ["video.mp4"]  # the MP3 is not a video file

    report = archive.sync_all()
    assert report.ok and sorted(report.uploaded) == ["downloads/YT001/record.json", "downloads/YT001/video.mp4",
                                                     "downloads/YT002/audio.mp3", "downloads/YT002/record.json"]
    assert report.removed == ["downloads/YT001/video.mp4"]  # the video left this computer, checked identical
    assert not store.media_path(video).exists() and store.media_path(sound).exists()  # the MP3 is small: it stays
    assert (archive.store.root / "downloads/YT001/video.mp4").stat().st_size == video.size_bytes
    assert archive.local_videos() == [] and services.cloud_pending(settings) == []

    for record, blob in ((video, "downloads/YT001/video.mp4"), (sound, "downloads/YT002/audio.mp3")):
        status = services.cloud_status(settings, record=record)
        assert status.saved and status.video_blob == blob  # an MP3 has no video file: its own file is the main one
    assert "Guardado na nuvem" in services.cloud_status(settings, record=sound).label
    assert services.cloud_video_url(settings, "downloads/YT001/video.mp4", video.save_name)  # the link that saves it

    assert archive.sync_all().uploaded == []  # nothing to send twice
    assert archive.restore_download("YT001") == ["downloads/YT001/video.mp4"]
    assert store.media_path(video).read_bytes() == (archive.store.root / "downloads/YT001/video.mp4").read_bytes()

    # the whole folder disappears: the record comes back first, then the files it names
    for folder in (store.folder("YT001"), store.folder("YT002")):
        for leftover in folder.iterdir():
            leftover.unlink()
        folder.rmdir()
    restored = archive.restore_download("YT001")
    assert restored[0] == "downloads/YT001/record.json" and store.load("YT001").title == "Big Buck Bunny"
    assert store.media_path(video).exists()
    with pytest.raises(cloud.CloudError, match="não está no acervo"):
        archive.restore_download("YT777")


@requires_ffmpeg
def test_the_commands(project, fake_ytdlp, capsys, monkeypatch):
    settings = make_settings(project, CLOUD)
    monkeypatch.setattr("kids_story_factory.main._settings", lambda args: settings)

    assert main(["youtube-download", "--url", LINK, "--height", "720", "--by", "Equipe"]) == 0
    assert "YT001: saved 'Big Buck Bunny' (180p, 0 MB)" in capsys.readouterr().out
    assert main(["youtube-download", "--url", LINK, "--height", "720"]) == 0
    assert "YT001: was already saved" in capsys.readouterr().out
    assert main(["youtube-download", "--url", LINK, "--audio-only"]) == 0
    assert "YT002: saved" in capsys.readouterr().out
    assert main(["youtube-download", "--url", LINK]) == 0  # no flags: the configured default quality
    assert fake_ytdlp.created[-1].options["format"] == downloads.format_selector(settings.downloads.default_height)
    capsys.readouterr()

    assert main(["youtube-download", "--url", "https://vimeo.com/1"]) == 1
    assert "error: Esse link não é do YouTube" in capsys.readouterr().out  # the line the app shows the operator

    assert main(["cloud-sync", "--download-id", "YT001"]) == 0
    assert "2 enviado(s)" in capsys.readouterr().out
    assert main(["cloud-status"]) == 0
    status = capsys.readouterr().out
    assert "YT001: saved (2 files)" in status and "YT002: NOT SAVED" in status
    assert main(["cloud-restore", "--download-id", "YT001"]) == 0
    assert "file(s) restored" in capsys.readouterr().out


def test_youtube_info_lists_the_qualities(project, monkeypatch, capsys):
    settings = make_settings(project)
    info = VideoInfo(video_id=VIDEO_ID, url=LINK, title="Big Buck Bunny", channel="Blender", duration=600, thumbnail="",
                     license="Creative Commons Attribution license (reuse allowed)", audio_size_bytes=10 * 1024 * 1024,
                     options=[QualityOption(2160, 3840, 60, 743 * 1024 * 1024), QualityOption(1080, 1920, 30, 0)])
    monkeypatch.setattr("kids_story_factory.main._settings", lambda args: settings)
    monkeypatch.setattr(downloads, "fetch_info", lambda s, url: info)
    assert main(["youtube-info", "--url", LINK]) == 0
    out = capsys.readouterr().out
    assert "Big Buck Bunny — Blender, 10.0 min, licence: Creative Commons" in out
    assert "2160p (4K) (60 fps): ~743 MB   [--height 2160]" in out and "1080p (Full HD) (30 fps): size unknown" in out
    assert "audio only (MP3): ~10 MB" in out

    def refuse(s, url):
        raise DownloadError("Esse vídeo é privado: só o dono consegue ver.")

    monkeypatch.setattr(downloads, "fetch_info", refuse)
    assert main(["youtube-info", "--url", LINK]) == 1 and "error: Esse vídeo é privado" in capsys.readouterr().out


def test_the_queued_task_goes_through_the_same_command(project, monkeypatch):
    settings = make_settings(project)
    assert ACTIONS["youtube_download"].label == "Baixar o vídeo"
    steps = build_steps("youtube_download", VIDEO_ID, settings, {"url": LINK, "height": 1080, "operator": "Equipe"})
    assert steps == [["youtube-download", "--url", LINK, "--height", "1080", "--by", "Equipe"]]
    sound = build_steps("youtube_download", VIDEO_ID, settings, {"url": LINK, "audio_only": True, "height": None})
    assert sound[0][3:5] == ["--audio-only", "--by"] and "--height" not in sound[0]
    assert "--height" in build_steps("youtube_download", VIDEO_ID, settings, {"url": LINK})[0]  # the configured quality

    store = JobStore(settings)
    monkeypatch.setattr(store, "ensure_worker", lambda: False)
    first = store.enqueue("youtube_download", VIDEO_ID, url=LINK, height=1080, title="Big Buck Bunny")
    assert store.enqueue("youtube_download", VIDEO_ID, url=LINK, height=720).id == first.id  # a double click
    assert store.enqueue("youtube_download", "outroVideo11", url=LINK, height=720).id != first.id
    assert {j.story_id for j in services.download_jobs(store)} == {VIDEO_ID, "outroVideo11"}


@requires_ffmpeg
def test_the_worker_sends_the_download_to_the_cloud_when_the_task_ends(project, fake_ytdlp, monkeypatch):
    settings = make_settings(project, CLOUD)
    store = DownloadStore(settings)
    seen = []
    real_run = subprocess.run  # the patch below replaces subprocess.run everywhere, ffprobe included

    def fake_run(command, **kwargs):  # noqa: ANN001, ANN003, ANN202 - stands in for the CLI subprocess
        if command[0] != sys.executable:
            return real_run(command, **kwargs)
        args = command[3:]
        seen.append(args[0])
        if args[0] == "youtube-download":
            downloads.download(settings, store, args[2], height=int(args[4]))
        if args[0] == "cloud-sync":
            Archive(settings).sync_all()
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr("kids_story_factory.app.worker.subprocess.run", fake_run)
    jobs = JobStore(settings)
    monkeypatch.setattr(jobs, "ensure_worker", lambda: False)
    job = jobs.enqueue("youtube_download", VIDEO_ID, url=LINK, height=720, title="Big Buck Bunny", operator="Equipe")
    run_job(jobs, job.id)
    assert jobs.load(job.id).status == "done" and seen == ["youtube-download", "cloud-sync"]
    (record,) = store.list()
    assert not store.media_path(record).exists()  # the video lives in the cloud now
    assert services.cloud_status(settings, record=record).saved


# ---------------------------------------------------------------------------------------------------- the page


@pytest.fixture
def page(app_project, monkeypatch):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    from kids_story_factory.app import pages

    pages._cloud_url.clear()
    pages._cloud_save_url.clear()
    monkeypatch.setattr(JobStore, "ensure_worker", lambda self: False)

    def run() -> "AppTest":
        at = AppTest.from_string("from kids_story_factory.app import pages\npages.youtube_download()\n", default_timeout=120)
        return at.run()

    return run


def _root() -> Path:
    import os

    return Path(os.environ["KSF_PROJECT_ROOT"])


def _info(**changes) -> VideoInfo:
    base = dict(video_id=VIDEO_ID, url=LINK, title="Big <b>Buck</b> Bunny", channel="Blender", duration=635, thumbnail="",
                license="Creative Commons Attribution license (reuse allowed)", audio_size_bytes=0,
                options=[QualityOption(2160, 3840, 60, 743 * 1024 * 1024), QualityOption(1080, 1920, 60, 288 * 1024 * 1024),
                         QualityOption(360, 640, 30, 49 * 1024 * 1024)])
    return VideoInfo(**{**base, **changes})


def test_the_page_starts_empty_and_asks_for_a_link(page):
    at = page()
    assert not at.exception, [e.value for e in at.exception]
    assert at.title[0].value == "⬇️ Baixar do YouTube"
    assert at.text_input[0].label == "Link do vídeo do YouTube"
    assert any("Nada baixado ainda" in i.value for i in at.info)
    assert any("Creative Commons" in c.value for c in at.caption)  # the reminder about the right to use the video


def test_the_operator_looks_a_video_up_chooses_a_quality_and_starts_the_download(page, monkeypatch):
    monkeypatch.setattr(downloads, "fetch_info", lambda settings, link: _info())
    at = page()
    at.text_input[0].input(f"{LINK}&list=PLxyz")
    at.button[0].click()  # the form's "Ver as opções de qualidade"
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "&lt;b&gt;Buck&lt;/b&gt;" in "".join(m.value for m in at.markdown)  # a title from YouTube is never raw HTML
    assert at.selectbox[0].options[0].startswith("2160p (4K) · 60 quadros/s — cerca de 743 MB")
    assert at.selectbox[0].index == 1  # the configured default (1080p), not the biggest file
    assert not any("AV1/VP9" in c.value for c in at.caption)  # 1080p keeps H.264: nothing to warn about

    at.selectbox[0].select_index(0).run()  # 4K: only AV1/VP9 exists up there
    assert any("AV1/VP9" in c.value for c in at.caption)

    at.selectbox[0].select_index(1).run()
    at.button(key=f"yt-go-{VIDEO_ID}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    (job,) = services.download_jobs(JobStore(make_settings(_root())))
    assert job.story_id == VIDEO_ID and job.options["height"] == 1080 and job.options["audio_only"] is False
    assert job.options["url"] == LINK and job.options["title"] == "Big <b>Buck</b> Bunny"
    assert any("Big <b>Buck</b> Bunny" in i.value and "Na fila" in i.value for i in at.info)  # shown while it waits


def test_a_link_that_does_not_work_is_explained_not_shown_as_an_error_screen(page, monkeypatch):
    def refuse(settings, link):
        raise DownloadError("Esse vídeo é privado: só o dono consegue ver.")

    monkeypatch.setattr(downloads, "fetch_info", refuse)
    at = page()
    at.text_input[0].input(LINK)
    at.button[0].click().run()
    assert not at.exception and at.error[0].value == "Esse vídeo é privado: só o dono consegue ver."

    at = page()
    at.button[0].click().run()  # nothing pasted
    assert at.error[0].value == "Cole primeiro o link do vídeo."


@requires_ffmpeg
def test_the_library_shows_saved_videos_and_a_failed_task_says_why(page, fake_ytdlp):
    settings = make_settings(_root())
    store = DownloadStore(settings)
    video, _ = downloads.download(settings, store, LINK, height=720)
    sound, _ = downloads.download(settings, store, LINK, height=None)
    at = page()
    assert not at.exception, [e.value for e in at.exception]
    assert at.subheader[0].value == "📚 Já baixados"
    assert {t.label for t in at.toggle} >= {"▶️ Assistir aqui", "🎧 Ouvir aqui", "💾 Salvar no meu computador"}
    assert any("Licença no YouTube: Creative Commons" in c.value for c in at.caption)
    assert any("180p (320×180)" in c.value for c in at.caption) and any("🎧 MP3" in c.value for c in at.caption)

    at.toggle(key=f"yt-save-{video.id}").set_value(True).run()  # the file is still on this computer: where it is
    assert not at.exception and any(str(store.media_path(video)) in c.value for c in at.caption)

    Archive(settings).sync_all()  # now it lives in the cloud: the page plays and saves from there
    at = page()
    at.toggle(key=f"yt-watch-{video.id}").set_value(True).run()
    at.toggle(key=f"yt-save-{video.id}").set_value(True).run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("O download começa direto da nuvem" in c.value for c in at.caption)

    jobs = JobStore(settings)
    failed = jobs.enqueue("youtube_download", "outroVideo11", url=LINK, height=720, title="Outro vídeo")
    failed.status, failed.message = "failed", "error: Esse vídeo é privado: só o dono consegue ver."
    jobs.save(failed)
    at = page()
    assert at.error[0].value == "Não consegui baixar “Outro vídeo”. Esse vídeo é privado: só o dono consegue ver."
    assert sound.id in {r.id for r in store.list()}


def test_the_production_page_and_the_connections_page_know_the_new_task(app_project, monkeypatch):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(JobStore, "ensure_worker", lambda self: False)
    JobStore(make_settings(_root())).enqueue("youtube_download", VIDEO_ID, url=LINK, height=720, title="Big Buck Bunny")
    production = AppTest.from_string("from kids_story_factory.app import pages\npages.production()\n", default_timeout=120).run()
    assert not production.exception, [e.value for e in production.exception]
    assert any("Baixando o vídeo do YouTube** · Big Buck Bunny" in m.value for m in production.markdown)

    from kids_story_factory.app.pages import friendly_log

    assert friendly_log("12:00:01 INFO  [YT001] download_youtube: download 40%") == ["⬇️ Baixando… 40%"]
    checks = services.connection_checks(make_settings(_root()))
    assert any(c["name"] == "Baixar vídeos do YouTube (yt-dlp)" for c in checks)


def test_the_azure_link_saves_the_file_under_a_readable_name(monkeypatch):
    """The signed link of the real store, with a stand-in for the Azure login: the name the browser saves the file
    under travels inside the signature, so it cannot be changed from outside."""
    import base64
    from datetime import UTC, datetime, timedelta
    from urllib.parse import parse_qs, urlparse

    from azure.storage.blob import UserDelegationKey

    from kids_story_factory.cloud import AzureCloudStore

    now = datetime.now(UTC)
    key = UserDelegationKey()
    key.signed_oid, key.signed_tid, key.signed_service, key.signed_version = "oid", "tid", "b", "2023-11-03"
    key.signed_start, key.signed_expiry = now - timedelta(minutes=5), now + timedelta(hours=3)
    key.value = base64.b64encode(b"k" * 32).decode()
    container = types.SimpleNamespace(
        account_name="stexample", _get_blob_service_client=lambda: types.SimpleNamespace(get_user_delegation_key=lambda a, b: key),
        get_blob_client=lambda blob: types.SimpleNamespace(url=f"https://stexample.blob.core.windows.net/videos/{blob}"))
    store = AzureCloudStore("https://stexample.blob.core.windows.net", "videos")
    monkeypatch.setattr(store, "_client", lambda: container)

    link = store.url("downloads/YT001/video.mp4", 120, "Título ç [360p].mp4")
    query = parse_qs(urlparse(link).query)
    assert link.startswith("https://stexample.blob.core.windows.net/videos/downloads/YT001/video.mp4?")
    assert query["rscd"] == ["attachment; filename*=UTF-8''T%C3%ADtulo%20%C3%A7%20%5B360p%5D.mp4"]
    assert query["sp"] == ["r"]  # read only
    assert "rscd" not in parse_qs(urlparse(store.url("downloads/YT001/video.mp4", 120)).query)  # playing: no download name
