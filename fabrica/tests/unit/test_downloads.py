"""YouTube downloads (downloads.py), offline: which links are accepted, what a video offers, the format asked from
yt-dlp, the errors in plain language, the progress and the library records. yt-dlp itself is never called here."""

from datetime import UTC, datetime

import pytest

from kids_story_factory import downloads
from kids_story_factory.app import services
from kids_story_factory.downloads import DownloadError, DownloadRecord, DownloadStore
from tests.conftest import make_settings

VIDEO_ID = "aqz-KE-bpKQ"
WATCH = f"https://www.youtube.com/watch?v={VIDEO_ID}"


@pytest.mark.parametrize("link", [
    WATCH,
    f"{WATCH}&list=PLabc&index=3&t=42s",  # a playlist link still means this one video
    f"https://youtu.be/{VIDEO_ID}?si=xyz",
    f"youtube.com/watch?v={VIDEO_ID}",  # pasted without https://
    f"  https://m.youtube.com/watch?v={VIDEO_ID}  ",
    f"https://www.youtube.com/shorts/{VIDEO_ID}",
    f"https://www.youtube.com/live/{VIDEO_ID}?feature=share",
    f"https://music.youtube.com/watch?v={VIDEO_ID}",
])
def test_a_youtube_video_link_becomes_the_canonical_link(link):
    assert downloads.parse_url(link) == (WATCH, VIDEO_ID)


@pytest.mark.parametrize("link", [
    "",
    "não é um link",
    "https://vimeo.com/123456789",
    "https://www.youtube.com/playlist?list=PLabc",  # a list, not a video
    "https://www.youtube.com/@canal",
    "https://www.youtube.com/watch?v=curto",  # not an 11-character id
    "file:///C:/Windows/win.ini",
    "javascript:alert(1)",
    f"https://evil.example.com/?u=youtube.com/watch?v={VIDEO_ID}",  # YouTube only in the query
    f"https://www.youtube.com.evil.example.com/watch?v={VIDEO_ID}",
    "https://[::1/watch?v=aqz-KE-bpKQ",  # broken address
])
def test_anything_else_is_refused_before_reaching_the_downloader(link):
    with pytest.raises(DownloadError):
        downloads.parse_url(link)


def test_the_format_asks_for_the_exact_height_before_falling_back():
    selector = downloads.format_selector(1080).split("/")
    assert selector[0] == "bestvideo[height=1080][vcodec^=avc1]+bestaudio[ext=m4a]"  # H.264 + AAC plays everywhere
    assert "bestvideo[height=1080]+bestaudio" in selector  # no H.264 (above 1080p): VP9/AV1 rather than a lower quality
    assert selector[-1] == "best[height<=1080]"  # the quality vanished: the best one below it
    # 4K must never be answered by the 1080p H.264: the exact height comes before any "up to"
    four_k = downloads.format_selector(2160)
    assert four_k.index("bestvideo[height=2160]+bestaudio") < four_k.index("bestvideo[height<=2160]")


RAW = {
    "id": VIDEO_ID, "title": "  Big Buck Bunny  ", "uploader": "Blender", "duration": 100, "thumbnail": "https://i.ytimg.com/x.webp",
    "license": "Creative Commons Attribution license (reuse allowed)",
    "formats": [
        {"format_id": "140", "ext": "m4a", "acodec": "mp4a.40.2", "vcodec": "none", "filesize": 1_600_000},
        {"format_id": "251", "ext": "webm", "acodec": "opus", "vcodec": "none", "filesize": 1_700_000},
        {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "height": 90},  # storyboard, not a quality
        {"format_id": "137", "height": 1080, "width": 1920, "vcodec": "avc1.640028", "acodec": "none", "fps": 30,
         "protocol": "https", "filesize": 20_000_000},
        {"format_id": "312", "height": 1080, "width": 1920, "vcodec": "avc1.64002a", "acodec": "none", "fps": 30,
         "protocol": "m3u8_native", "tbr": 9000},  # HLS variant: never what the download picks
        {"format_id": "248", "height": 1080, "width": 1920, "vcodec": "vp09.00", "acodec": "none", "fps": 30,
         "protocol": "https", "filesize": 12_000_000},
        {"format_id": "401", "height": 2160, "width": 3840, "vcodec": "av01.0.12M.08", "acodec": "none", "fps": 60,
         "protocol": "https", "tbr": 8000},  # no size, only the bit rate
        {"format_id": "271", "height": 2160, "width": 3840, "vcodec": "vp09.00", "acodec": "none", "fps": 60,
         "protocol": "https", "tbr": 17000},
    ],
}


def test_the_qualities_offered_carry_the_size_the_download_will_have():
    info = downloads.video_info(RAW, WATCH)
    assert (info.video_id, info.title, info.channel, info.duration) == (VIDEO_ID, "Big Buck Bunny", "Blender", 100)
    assert info.license.startswith("Creative Commons")
    assert [o.label for o in info.options] == ["2160p (4K)", "1080p (Full HD)"]  # best first, storyboard ignored
    best, hd = info.options
    assert info.audio_size_bytes == 1_600_000  # the AAC stream, as the download picks it
    assert hd.size_bytes == 20_000_000 + 1_600_000  # H.264 over the VP9 and the HLS variant
    assert best.size_bytes == 8000 * 1000 // 8 * 100 + 1_600_000  # AV1 over VP9; length x bit rate when no size is given
    assert (best.fps, hd.fps) == (60, 30)


def test_a_vertical_short_is_named_by_its_shorter_side():
    short = {**RAW, "formats": [{"format_id": "137", "height": 1920, "width": 1080, "vcodec": "avc1.640028",
                                 "acodec": "none", "fps": 30, "protocol": "https", "filesize": 5_000_000}]}
    (option,) = downloads.video_info(short, WATCH).options
    assert option.label == "1080p (Full HD)" and option.short_side == 1080
    assert option.height == 1920  # what yt-dlp is asked for
    assert downloads.quality_name(1080, 1920) == downloads.quality_name(1920, 1080)


@pytest.mark.parametrize("message, expected", [
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", "é privado"),
    ("ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate", "restrição de idade"),
    ("ERROR: [youtube] x: Sign in to confirm you’re not a bot", "não somos um robô"),
    ("ERROR: [youtube] x: This video is unavailable", "não está disponível"),
    ("ERROR: [youtube] x: Join this channel to get access to members-only content", "só para membros"),
    ("ERROR: Requested format is not available. Use --list-formats", "Essa qualidade não existe"),
    ("ERROR: unable to download video data: HTTP Error 429: Too Many Requests", "limitou os downloads"),
    ("ERROR: [Errno 11001] getaddrinfo failed", "Confira a internet"),
    ("ERROR: [Errno 28] No space left on device", "espaço no disco"),
])
def test_yt_dlp_errors_are_told_in_plain_language(message, expected):
    assert expected in downloads.explain(message)


def test_an_unknown_error_points_at_the_program_being_out_of_date():
    text = downloads.explain("ERROR: [youtube] abc: Some brand new YouTube change\nmore lines")
    assert "atualizar" in text and "Some brand new YouTube change" in text and "ERROR" not in text


def test_progress_is_one_sweep_over_picture_and_sound_and_never_goes_back():
    seen: list[float] = []
    progress = downloads.Progress(seen.append, expected_bytes=100)
    progress.hook({"status": "downloading", "filename": "v.f137.mp4", "downloaded_bytes": 40, "total_bytes": 80})
    progress.hook({"status": "finished", "filename": "v.f137.mp4", "downloaded_bytes": 80, "total_bytes": 80})
    progress.hook({"status": "downloading", "filename": "v.f140.m4a", "downloaded_bytes": 10, "total_bytes": 20})
    assert seen == [0.4, 0.8, 0.9]  # the sound does not restart the percentage
    progress.hook({"status": "finished", "filename": "v.f140.m4a", "total_bytes": 20})
    progress.hook({"status": "downloading", "filename": "v.f140.m4a", "downloaded_bytes": 5, "total_bytes": 20})
    assert seen[-2:] == [1.0, 1.0]
    progress.hook({"status": "error", "filename": "x"})  # not a progress message
    assert len(seen) == 5


def test_live_streams_and_very_long_videos_are_not_downloaded(project):
    settings = make_settings(project, {"downloads": {"max_minutes": 60}})
    downloads._check_allowed(settings, {"duration": 59 * 60})
    with pytest.raises(DownloadError, match="ao vivo"):
        downloads._check_allowed(settings, {"is_live": True})
    with pytest.raises(DownloadError, match="ao vivo"):
        downloads._check_allowed(settings, {"live_status": "is_upcoming", "duration": 0})
    with pytest.raises(DownloadError, match="limite de 1 horas"):
        downloads._check_allowed(settings, {"duration": 3 * 3600})


def test_library_ids_listing_and_the_name_the_file_is_saved_under(project):
    settings = make_settings(project)
    store = DownloadStore(settings)
    assert store.next_id() == "YT001" and store.list() == []
    first = DownloadRecord(id="YT001", video_id=VIDEO_ID, url=WATCH, title='Aula: "dados" / parte 1?', kind="video",
                           quality="1080p", requested_height=1080, media_file="video.mp4", created_at="2026-10-01T10:00:00Z")
    second = first.model_copy(update={"id": "YT002", "quality": "MP3", "requested_height": 0, "kind": "audio",
                                      "media_file": "audio.mp3", "created_at": "2026-10-02T10:00:00Z"})
    store.save(first)
    store.save(second)
    assert [r.id for r in store.list()] == ["YT002", "YT001"]  # newest first
    assert store.next_id() == "YT003"
    assert store.find(VIDEO_ID, 1080).id == "YT001" and store.find(VIDEO_ID, 0).id == "YT002"
    assert store.find(VIDEO_ID, 720) is None and store.find("outro-id-aa", 1080) is None
    assert first.save_name == "Aula dados parte 1 [1080p].mp4"  # no characters Windows refuses
    assert second.save_name.endswith("[MP3].mp3")
    assert store.media_path(first) == store.folder("YT001") / "video.mp4"
    with pytest.raises(DownloadError):
        store.require("YT999")


def test_the_youtube_download_program_is_reported_when_it_is_missing_or_old(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"C:/bin/{name}")
    monkeypatch.setattr("importlib.metadata.version", lambda name: "2026.10.21")
    ok, detail, _ = services.ytdlp_check(today=datetime(2026, 11, 20, tzinfo=UTC))
    assert ok and "2026.10.21" in detail
    ok, detail, fix = services.ytdlp_check(today=datetime(2027, 3, 1, tzinfo=UTC))  # months later: YouTube has changed
    assert not ok and "dias atrás" in detail and "pip install -U yt-dlp" in fix
    monkeypatch.setattr("shutil.which", lambda name: None)  # no Node.js or Deno: the high qualities are slow or missing
    ok, detail, _ = services.ytdlp_check(today=datetime(2026, 11, 20, tzinfo=UTC))
    assert not ok and "Node.js" in detail
