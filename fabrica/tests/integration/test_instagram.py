"""Instagram Reels of a standalone video: what goes, the approval, the guarantees (never in DEV, never twice,
crash recovery), the Graph API calls, the connection of the profile and the app panel — all offline."""

import json
import subprocess
from pathlib import Path

import pytest

from kids_story_factory import instagram_auth
from kids_story_factory.app import services
from kids_story_factory.app.jobs import JobStore, build_steps
from kids_story_factory.instagram_auth import InstagramAuthError, InstagramToken
from kids_story_factory.main import main
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import ProviderError
from kids_story_factory.providers.factory import ProviderOverrides
from kids_story_factory.providers.instagram_provider import InstagramGraphProvider
from kids_story_factory.providers.mock import MockInstagramProvider
from kids_story_factory.standalone import (
    StandaloneError,
    StandaloneStore,
    approve_instagram,
    default_instagram_caption,
    instagram_caption_text,
    instagram_errors,
    instagram_shape,
    instagram_warnings,
    publish_instagram,
    remove_reels,
    set_instagram_text,
    set_reels,
)
from kids_story_factory.video.ffmpeg import resolve_tools
from kids_story_factory.config import deep_merge
from tests.conftest import SERVICE_ON, make_settings
from tests.integration.test_app import app_project  # noqa: F401 - fixture

LIVE = {"pipeline": {"enable_upload": True}, "instagram": {"poll_seconds": 0, "upload_grace_seconds": 0}}
# the profile the app is locked to in the connection tests (instagram.username ships empty)
PROFILE = {"instagram": {"username": "sua_marca"}}


def _video(path: Path, size: str, seconds: float = 4) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([resolve_tools().ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", str(seconds), "-pix_fmt", "yuv420p", "-shortest",
                    str(path)], check=True)
    return path


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    return _video(tmp_path / "incoming" / "receita.mp4", "320x180")


@pytest.fixture
def vertical(tmp_path: Path) -> Path:
    return _video(tmp_path / "incoming" / "receita_reels.mp4", "180x320")


def _profile(settings) -> dict:
    return json.loads((settings.path(settings.paths.cache) / "mock_instagram_profile.json").read_text(encoding="utf-8"))


def _ready(project: Path, clip: Path, vertical: Path | None = None, caption: str = "É dia de bolo! Segue o perfil."):
    settings = make_settings(project, overrides=deep_merge(LIVE, SERVICE_ON), mode="STAGING")
    store = StandaloneStore(settings)
    record = store.create(clip, title="É dia de bolo", description="Domingo, 17h30.", tags=["Receitas", "Bolo Caseiro"])
    if vertical is not None:
        set_reels(store, record.id, vertical, by="Equipe")
    set_instagram_text(store, record.id, caption=caption, cover_seconds=2, by="Equipe")
    return settings, store, ProductionContext.build(settings), record.id


# ------------------------------------------------------------------------------------------- what goes


def test_vertical_version_caption_and_limits(project, clip, vertical, tmp_path):
    settings = make_settings(project, overrides=SERVICE_ON)
    store = StandaloneStore(settings)
    record = store.create(clip, title="É dia de bolo", description="Domingo, 17h30.", tags=["Receitas", "Bolo Caseiro"])
    assert instagram_shape(record)[1:3] == (320, 180) and "deitado" in instagram_warnings(record)[0]
    assert default_instagram_caption(record) == "É dia de bolo\n\nDomingo, 17h30.\n\n#Receitas #BoloCaseiro"
    # padrão do projeto: a legenda sempre convida a curtir e seguir; o convite só entra quando o texto não convida
    # chamada do serviço ligada (SERVICE_ON): depois do convite, a legenda avisa que este tipo de vídeo é um serviço
    posted_text = instagram_caption_text(settings, record)
    assert posted_text.endswith(f"{settings.instagram.caption_footer}\n\n{settings.instagram.service_footer}")
    assert "na sua empresa" in settings.instagram.service_footer and "direct" in settings.instagram.service_footer
    record.instagram_caption = "Segue o perfil! Quer vídeos assim na sua empresa? Me chama."
    assert instagram_caption_text(settings, record) == record.instagram_caption  # já convida e já oferece: nada entra
    record.instagram_caption = ""
    # conteúdo eleitoral, infantil ou de família: a chamada do serviço NUNCA entra, mas o convite a curtir e seguir continua entrando
    record.no_service_cta = True
    eleitoral = instagram_caption_text(settings, record)
    assert "na sua empresa" not in eleitoral and eleitoral.endswith(settings.instagram.caption_footer)
    record.no_service_cta = False

    record = set_reels(store, record.id, vertical, by="Equipe")
    assert record.reels_file == "reels.mp4" and vertical.exists()  # copied, original untouched
    assert instagram_shape(record)[1:3] == (180, 320) and instagram_warnings(record) == []
    assert store.video_path(record).name == "video.mp4"  # the YouTube file is still the horizontal one

    record = set_instagram_text(store, record.id, caption="  Curte e segue o perfil! #Receitas  ", cover_seconds=1.5)
    assert instagram_caption_text(settings, record) == (
        f"Curte e segue o perfil! #Receitas\n\n{settings.instagram.service_footer}")
    assert instagram_errors(settings, store, record) == []

    too_many = set_instagram_text(store, record.id, caption="segue " + " ".join(f"#t{i}" for i in range(31)))
    assert any("hashtags" in e for e in instagram_errors(settings, store, too_many))
    long = set_instagram_text(store, record.id, caption="segue " + "a" * 2300)
    assert any("2200" in e for e in instagram_errors(settings, store, long))
    late = set_instagram_text(store, record.id, caption="segue o perfil", cover_seconds=99)
    assert any("capa" in e for e in instagram_errors(settings, store, late))

    short = store.create(_video(tmp_path / "curto.mp4", "180x320", seconds=1.5), title="Curto")
    assert any("pelo menos 3 segundos" in e for e in instagram_errors(settings, store, short))
    with pytest.raises(StandaloneError, match="MP4 ou MOV"):
        set_reels(store, record.id, _video(tmp_path / "v.mkv", "180x320"))

    record = remove_reels(store, record.id)
    assert record.reels_file is None and instagram_shape(record)[1:3] == (320, 180)
    assert not (store.folder(record.id) / "reels.mp4").exists()


# ------------------------------------------------------------------------------------------- guarantees


def test_post_is_guarded_approved_and_never_duplicated(project, clip, vertical):
    dev = make_settings(project, overrides=LIVE)
    store = StandaloneStore(dev)
    record = store.create(clip, title="É dia de bolo")
    with pytest.raises(StandaloneError, match="DEV mode"):
        publish_instagram(ProductionContext.build(dev), store, record.id)

    settings, store, ctx, video_id = _ready(project, clip, vertical)
    with pytest.raises(StandaloneError, match="approval pending"):
        publish_instagram(ctx, store, video_id)
    assert not (settings.path(settings.paths.cache) / "mock_instagram_profile.json").exists()  # nothing was sent

    approve_instagram(store, video_id, by="Equipe")
    posted = publish_instagram(ctx, store, video_id)
    assert posted.instagram_state == "PUBLISHED" and posted.instagram_media_id == "MOCKMEDIA0001"
    assert posted.instagram_url == "https://www.instagram.com/reel/MOCKMEDIA0001/" and posted.instagram_published_at
    profile = _profile(settings)
    container = profile["containers"]["MOCKCONTAINER0001"]
    assert container["caption"] == f"É dia de bolo! Segue o perfil.\n\n{settings.instagram.service_footer}"
    assert container["thumb_offset_ms"] == 2000
    assert container["bytes"] == (store.folder(video_id) / "reels.mp4").stat().st_size  # the vertical file went
    assert posted.video_id is None  # independent from YouTube

    again = publish_instagram(ctx, store, video_id)
    assert again.instagram_media_id == posted.instagram_media_id
    assert len(_profile(settings)["media"]) == 1 and len(_profile(settings)["containers"]) == 1

    with pytest.raises(StandaloneError, match="já foi publicado"):
        set_instagram_text(store, video_id, caption="outra legenda")
    with pytest.raises(StandaloneError, match="Instagram"):
        store.delete(video_id)


def test_changing_what_goes_asks_for_the_approval_again(project, clip, vertical):
    settings, store, ctx, video_id = _ready(project, clip)
    approve_instagram(store, video_id, by="Equipe")
    assert set_instagram_text(store, video_id, caption="É dia de bolo! Segue o perfil.", cover_seconds=2).instagram_approved
    assert not set_instagram_text(store, video_id, caption="Outra legenda, segue o perfil").instagram_approved
    approve_instagram(store, video_id, by="Equipe")
    assert not set_reels(store, video_id, vertical).instagram_approved
    with pytest.raises(StandaloneError, match="approval pending"):
        publish_instagram(ctx, store, video_id)


def test_modified_file_blocks_the_post(project, clip, vertical):
    settings, store, ctx, video_id = _ready(project, clip, vertical)
    approve_instagram(store, video_id, by="Equipe")
    (store.folder(video_id) / "reels.mp4").write_bytes(b"not the approved video")
    with pytest.raises(StandaloneError, match="modified"):
        publish_instagram(ctx, store, video_id)


def test_interrupted_runs_never_post_twice(project, clip, vertical):
    # 1) the post was created but the process died before saving its id
    settings, store, ctx, video_id = _ready(project, clip, vertical)
    record = approve_instagram(store, video_id, by="Equipe")
    provider = ctx.providers.instagram
    container = provider.create_reel_container(caption=instagram_caption_text(settings, record), share_to_feed=True,
                                               thumb_offset_ms=0)
    provider.upload_video(container, store.folder(video_id) / "reels.mp4")
    while provider.container_status(container)[0] != "FINISHED":
        pass
    media_id = provider.publish(container)
    record.instagram_container_id, record.instagram_state = container, "PUBLISHING"
    store.save(record)
    recovered = publish_instagram(ctx, store, video_id)
    assert recovered.instagram_media_id == media_id and recovered.instagram_state == "PUBLISHED"
    assert len(_profile(settings)["media"]) == 1 and len(_profile(settings)["containers"]) == 1


def test_interrupted_processing_resumes_the_same_container(project, clip, vertical):
    settings, store, ctx, video_id = _ready(project, clip, vertical)
    record = approve_instagram(store, video_id, by="Equipe")
    provider = ctx.providers.instagram
    container = provider.create_reel_container(caption="x", share_to_feed=True, thumb_offset_ms=0)
    provider.upload_video(container, store.folder(video_id) / "reels.mp4")
    record.instagram_container_id, record.instagram_state = container, "PROCESSING"
    store.save(record)
    done = publish_instagram(ctx, store, video_id)
    assert done.instagram_state == "PUBLISHED" and list(_profile(settings)["containers"]) == [container]


def test_interrupted_upload_starts_a_fresh_container(project, clip, vertical):
    settings, store, ctx, video_id = _ready(project, clip, vertical)
    record = approve_instagram(store, video_id, by="Equipe")
    stale = ctx.providers.instagram.create_reel_container(caption="x", share_to_feed=True, thumb_offset_ms=0)
    record.instagram_container_id, record.instagram_state = stale, "UPLOADING"  # the file never arrived
    store.save(record)
    done = publish_instagram(ctx, store, video_id)
    profile = _profile(settings)
    assert done.instagram_container_id != stale and len(profile["media"]) == 1
    assert profile["containers"][stale]["status"] == "IN_PROGRESS"  # never published


class _Flaky(MockInstagramProvider):
    """The mock profile with one programmable failure."""

    def __init__(self, state_file: Path, **failures: object) -> None:
        super().__init__(state_file, quota_total=int(failures.pop("quota_total", 100)))  # type: ignore[arg-type]
        self.failures = failures

    def upload_video(self, container_id, video_path, *, progress=None):  # noqa: ANN001, ANN201
        if self.failures.pop("upload", None):
            raise ProviderError("Instagram upload failed: unauthorized user request", provider="instagram",
                                status_code=400, retryable=False)
        return super().upload_video(container_id, video_path, progress=progress)

    def container_status(self, container_id):  # noqa: ANN001, ANN201
        if self.failures.get("status"):
            return str(self.failures["status"]), "codec not supported"
        return super().container_status(container_id)

    def publish(self, container_id):  # noqa: ANN001, ANN201
        media_id = super().publish(container_id)
        if self.failures.pop("lost_answer", None):
            raise ProviderError("Instagram publish failed: ConnectionError", provider="instagram", retryable=True)
        return media_id


def _flaky_context(settings, **failures: object):
    state = settings.path(settings.paths.cache) / "mock_instagram_profile.json"
    return ProductionContext.build(settings, overrides=ProviderOverrides(instagram=_Flaky(state, **failures)))


def test_failures_are_recorded_and_the_retry_starts_clean(project, clip, vertical):
    settings, store, _, video_id = _ready(project, clip, vertical)
    approve_instagram(store, video_id, by="Equipe")
    with pytest.raises(ProviderError, match="unauthorized"):
        publish_instagram(_flaky_context(settings, upload=True), store, video_id)
    failed = store.require(video_id)
    assert failed.instagram_state == "FAILED" and failed.instagram_container_id is None
    assert "unauthorized" in failed.instagram_failure and not _profile(settings)["media"]
    status = services.instagram_status(failed, None, connected=True)
    assert status.key == "attention" and services.instagram_actions(status)[0].key == "standalone_instagram_again"

    with pytest.raises(StandaloneError, match="recusou o vídeo"):
        publish_instagram(_flaky_context(settings, status="ERROR"), store, video_id)
    assert store.require(video_id).instagram_state == "FAILED" and not _profile(settings)["media"]

    with pytest.raises(StandaloneError, match="24 horas"):
        publish_instagram(_full_quota(settings), store, video_id)

    done = publish_instagram(ProductionContext.build(settings), store, video_id)  # approval still valid
    assert done.instagram_state == "PUBLISHED" and done.instagram_failure is None and len(_profile(settings)["media"]) == 1


def _full_quota(settings):
    class Full(_Flaky):
        def publishing_quota(self):  # noqa: ANN201
            return {"used": 100, "total": 100}

    state = settings.path(settings.paths.cache) / "mock_instagram_profile.json"
    return ProductionContext.build(settings, overrides=ProviderOverrides(instagram=Full(state)))


def test_upload_error_is_not_a_failure_when_the_file_arrived(project, clip, vertical):
    # real API (10/2026): 400 ProcessingFailedError after ~30 s, and the container turns FINISHED right after
    class LateAnswer(_Flaky):
        def upload_video(self, container_id, video_path, *, progress=None):  # noqa: ANN001, ANN201
            MockInstagramProvider.upload_video(self, container_id, video_path, progress=progress)
            raise ProviderError("Instagram upload failed: Request processing failed (ProcessingFailedError)",
                                provider="instagram", status_code=400, retryable=False)

    settings, store, _, video_id = _ready(project, clip, vertical)
    settings = settings.model_copy(update={"instagram": settings.instagram.model_copy(update={"upload_grace_seconds": 5})})
    approve_instagram(store, video_id, by="Equipe")
    state = settings.path(settings.paths.cache) / "mock_instagram_profile.json"
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(instagram=LateAnswer(state)))
    done = publish_instagram(ctx, store, video_id)
    assert done.instagram_state == "PUBLISHED" and done.instagram_failure is None
    assert len(_profile(settings)["media"]) == 1 and len(_profile(settings)["containers"]) == 1


def test_long_reels_go_through_temporary_hosting(project, clip, vertical):
    # real API (10/2026): the direct upload only accepts light videos; with a URL Instagram downloads and processes it
    from kids_story_factory.staging import MockStaging, build_staging

    settings, store, _, video_id = _ready(project, clip, vertical)
    settings = settings.model_copy(update={"instagram": settings.instagram.model_copy(update={"staging": "mock"})})
    assert isinstance(build_staging(settings), MockStaging) and build_staging(make_settings(project)) is None
    approve_instagram(store, video_id, by="Equipe")

    class NoUpload(MockInstagramProvider):
        def upload_video(self, container_id, video_path, *, progress=None):  # noqa: ANN001, ANN201
            raise AssertionError("with hosting the file is never sent by direct upload")

    state = settings.path(settings.paths.cache) / "mock_instagram_profile.json"
    ctx = ProductionContext.build(settings, overrides=ProviderOverrides(instagram=NoUpload(state)))
    done = publish_instagram(ctx, store, video_id)
    staging = ctx.providers.staging
    record = store.require(video_id)
    name = f"AV001-{record.reels_hash[:12]}.mp4"
    assert done.instagram_state == "PUBLISHED" and done.instagram_media_id == "MOCKMEDIA0001"
    assert _profile(settings)["containers"]["MOCKCONTAINER0001"]["video_url"] == f"https://staging.invalid/{name}?sig=mock"
    assert staging.removed == [name] and staging.files == {}  # the hosted copy does not outlive the post

    # hosting unavailable: nothing reaches Instagram and the reason is recorded
    other = store.create(clip, title="Outro vídeo")
    set_instagram_text(store, other.id, caption="segue o perfil")
    approve_instagram(store, other.id, by="Equipe")
    store.video_path(store.require(other.id)).rename(store.folder(other.id) / "sumiu.mp4")
    with pytest.raises(StandaloneError, match="missing or modified"):
        publish_instagram(ctx, store, other.id)
    assert len(_profile(settings)["containers"]) == 1


def test_graph_provider_asks_instagram_to_download_a_hosted_file(project):
    cfg = make_settings(project).instagram
    session = _Session([("/178/media", 200, {"id": "777"})])
    provider = InstagramGraphProvider(cfg, TOKEN, "178", session=session)  # type: ignore[arg-type]
    assert provider.create_reel_container(caption="Avanti!", share_to_feed=True, thumb_offset_ms=126000,
                                          video_url="https://conta.blob.core.windows.net/c/v.mp4?sig=x") == "777"
    assert session.calls[0]["data"] == {"media_type": "REELS", "caption": "Avanti!", "share_to_feed": "true",
                                        "video_url": "https://conta.blob.core.windows.net/c/v.mp4?sig=x",
                                        "thumb_offset": 126000}


def test_a_lost_answer_from_publish_is_recovered_not_repeated(project, clip, vertical):
    settings, store, _, video_id = _ready(project, clip, vertical)
    approve_instagram(store, video_id, by="Equipe")
    done = publish_instagram(_flaky_context(settings, lost_answer=True), store, video_id)
    assert done.instagram_state == "PUBLISHED" and done.instagram_media_id == "MOCKMEDIA0001"
    assert len(_profile(settings)["media"]) == 1


# ------------------------------------------------------------------------------------------- Graph API


class _Response:
    def __init__(self, status: int, body: object) -> None:
        self.status_code, self._body = status, body
        self.text = json.dumps(body)

    def json(self) -> object:
        return self._body


class _Session:
    """Records every call and answers from a list of (path fragment, status, body)."""

    def __init__(self, answers: list[tuple[str, int, object]]) -> None:
        self.answers, self.calls = list(answers), []

    def _answer(self, method: str, url: str, **kwargs: object) -> _Response:
        body = kwargs.get("data")
        if hasattr(body, "read"):
            kwargs["sent"] = body.read()  # type: ignore[union-attr]
        self.calls.append({"method": method, "url": url, **kwargs})
        for index, (fragment, status, answer) in enumerate(self.answers):
            if fragment in url:
                del self.answers[index]
                return _Response(status, answer)
        raise AssertionError(f"unexpected call {method} {url}")

    def request(self, method: str, url: str, **kwargs: object) -> _Response:
        return self._answer(method, url, **kwargs)

    def get(self, url: str, **kwargs: object) -> _Response:
        return self._answer("GET", url, **kwargs)

    def post(self, url: str, **kwargs: object) -> _Response:
        return self._answer("POST", url, **kwargs)


TOKEN = "EAAB-secret-page-token"


def test_graph_provider_speaks_the_documented_protocol(project, vertical):
    cfg = make_settings(project).instagram
    session = _Session([
        ("/178/media_publish", 200, {"id": "999"}),
        ("/178/media", 200, {"id": "555", "uri": "https://rupload.facebook.com/ig-api-upload/v25.0/555"}),
        ("rupload.facebook.com/ig-api-upload/v25.0/555", 200, {"success": True, "message": "Upload successful."}),
        ("/555", 200, {"status_code": "FINISHED", "status": "Finished"}),
        ("/999", 200, {"id": "999", "permalink": "https://www.instagram.com/reel/abc/"}),
        ("/178/content_publishing_limit", 200, {"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]}),
    ])
    provider = InstagramGraphProvider(cfg, TOKEN, "178", session=session)  # type: ignore[arg-type]
    seen = []
    assert provider.create_reel_container(caption="Avanti!", share_to_feed=True, thumb_offset_ms=2500) == "555"
    provider.upload_video("555", vertical, progress=seen.append)
    assert provider.container_status("555") == ("FINISHED", "Finished")
    assert provider.publish("555") == "999"
    assert provider.media_info("999")["permalink"].endswith("/reel/abc/")
    assert provider.publishing_quota() == {"used": 3, "total": 100}

    create, upload, _, publish = session.calls[:4]
    assert create["url"] == "https://graph.facebook.com/v25.0/178/media"
    assert create["data"] == {"media_type": "REELS", "upload_type": "resumable", "caption": "Avanti!",
                              "share_to_feed": "true", "thumb_offset": 2500}
    assert upload["headers"] == {"Authorization": f"OAuth {TOKEN}", "offset": "0",
                                 "file_size": str(vertical.stat().st_size), "Content-Type": "application/octet-stream"}
    assert upload["sent"] == vertical.read_bytes() and seen[-1] == 1.0
    assert publish["data"] == {"creation_id": "555"}
    for call in session.calls:  # the token only ever travels in the Authorization header
        assert TOKEN not in call["url"] and TOKEN not in json.dumps(call.get("params") or {})
        assert TOKEN not in json.dumps(call.get("data") if isinstance(call.get("data"), dict) else {})


def test_graph_errors_are_translated(project, vertical):
    cfg = make_settings(project).instagram
    expired = {"error": {"message": "Error validating access token", "code": 190, "fbtrace_id": "T1"}}
    limited = {"error": {"message": "Application request limit reached", "code": 4}}
    session = _Session([("/178/media", 400, expired), ("/178/media_publish", 400, limited),
                        ("ig-api-upload", 400, {"debug_info": {"retriable": False, "message": "unauthorized user request"}})])
    provider = InstagramGraphProvider(cfg, TOKEN, "178", session=session)  # type: ignore[arg-type]
    with pytest.raises(ProviderError) as token_error:
        provider.create_reel_container(caption="x", share_to_feed=True, thumb_offset_ms=0)
    assert not token_error.value.retryable and "reconecte o Instagram" in str(token_error.value)
    assert TOKEN not in str(token_error.value)
    with pytest.raises(ProviderError) as rate:
        provider.publish("555")
    assert rate.value.retryable and rate.value.is_quota_error
    with pytest.raises(ProviderError, match="unauthorized user request"):
        provider.upload_video("555", vertical)

    insecure = cfg.model_copy(update={"upload_host": "http://rupload.example.com"})
    with pytest.raises(ProviderError, match="non-HTTPS"):
        InstagramGraphProvider(insecure, TOKEN, "178", session=_Session([])).upload_video("555", vertical)  # type: ignore[arg-type]
    with pytest.raises(ProviderError, match="not connected"):
        InstagramGraphProvider(cfg, "", "178")


# ------------------------------------------------------------------------------------------- connection

PAGES = {"data": [
    {"id": "P1", "name": "Outra Página", "access_token": "page-token-other",
     "instagram_business_account": {"id": "IG1", "username": "outro_perfil"}},
    {"id": "P2", "name": "Sua Marca", "access_token": "page-token-sua-marca",
     "instagram_business_account": {"id": "IG2", "username": "Sua_Marca"}},
    {"id": "P3", "name": "Sem Instagram", "access_token": "page-token-none"},
]}
SCOPES = {"data": {"expires_at": 0, "scopes": ["instagram_basic", "instagram_content_publish", "pages_show_list"]}}


def test_connect_keeps_only_the_page_token_of_the_configured_profile(project):
    settings = make_settings(project, overrides=PROFILE)
    session = _Session([("oauth/access_token", 200, {"access_token": "long-lived-user-token"}),
                        ("me/accounts", 200, PAGES), ("debug_token", 200, SCOPES)])
    saved = instagram_auth.connect(settings, "  short-user-token ", app_id="123", app_secret="app-secret", session=session)  # type: ignore[arg-type]
    assert (saved.access_token, saved.ig_user_id, saved.page_name) == ("page-token-sua-marca", "IG2", "Sua Marca")
    assert saved.days_left() is None  # a Page token from a long-lived user token does not expire
    exchange, accounts, _ = session.calls
    assert exchange["params"]["fb_exchange_token"] == "short-user-token" and exchange["params"]["client_secret"] == "app-secret"
    assert accounts["headers"] == {"Authorization": "Bearer long-lived-user-token"}
    stored = instagram_auth.load_token(settings)
    assert stored == saved and instagram_auth.token_file(settings).parent.name == "secrets"
    assert instagram_auth.forget_token(settings) and instagram_auth.load_token(settings) is None


def test_connect_refuses_other_profiles_missing_permissions_and_bad_tokens(project):
    settings = make_settings(project, overrides=PROFILE)
    other = {"data": [PAGES["data"][0]]}
    with pytest.raises(InstagramAuthError, match="outro perfil"):
        instagram_auth.connect(settings, "t", session=_Session([("me/accounts", 200, other)]))  # type: ignore[arg-type]
    limited = {"data": {"expires_at": 0, "scopes": ["instagram_basic"]}}
    with pytest.raises(InstagramAuthError, match="instagram_content_publish"):
        instagram_auth.connect(settings, "t", session=_Session([("me/accounts", 200, PAGES), ("debug_token", 200, limited)]))  # type: ignore[arg-type]
    bad = {"error": {"message": "Invalid OAuth access token", "code": 190}}
    with pytest.raises(InstagramAuthError, match="inválido ou já expirou"):
        instagram_auth.connect(settings, "t", session=_Session([("me/accounts", 400, bad), ("/me", 400, bad)]))  # type: ignore[arg-type]
    with pytest.raises(InstagramAuthError, match="nenhum perfil"):
        instagram_auth.connect(settings, "t", session=_Session([("me/accounts", 200, {"data": []}), ("/me", 200, {"id": "P9"})]))  # type: ignore[arg-type]
    with pytest.raises(InstagramAuthError, match="Cole o token"):
        instagram_auth.connect(settings, "   ")
    assert instagram_auth.load_token(settings) is None  # nothing was stored


def test_connect_names_the_permissions_the_meta_window_did_not_grant(project):
    # real case (10/10/2026): the Meta window was closed, so the token kept only the WhatsApp permissions
    settings = make_settings(project)
    granted = {"data": [{"permission": "whatsapp_business_management", "status": "granted"},
                        {"permission": "instagram_basic", "status": "declined"},
                        {"permission": "instagram_content_publish", "status": "declined"},
                        {"permission": "pages_show_list", "status": "granted"}]}
    session = _Session([("me/accounts", 200, {"data": []}), ("me/permissions", 200, granted)])
    with pytest.raises(InstagramAuthError) as refused:
        instagram_auth.connect(settings, "user-token-whatsapp-only", session=session)  # type: ignore[arg-type]
    message = str(refused.value)
    assert "não liberou estas permissões" in message and "aceite as permissões" in message
    assert "instagram_basic, instagram_content_publish, pages_read_engagement" in message
    assert "pages_show_list" not in message and "whatsapp" not in message
    assert [c["url"].rsplit("/", 2)[-2:] for c in session.calls] == [["me", "accounts"], ["me", "permissions"]]
    assert instagram_auth.load_token(settings) is None


def test_connect_accepts_a_page_token_and_reports_its_expiry(project):
    settings = make_settings(project, overrides=PROFILE)
    page = {"id": "P2", "name": "Sua Marca",
            "instagram_business_account": {"id": "IG2", "username": "sua_marca"}}
    expiring = {"data": {"expires_at": 4102444800, "scopes": ["instagram_basic", "instagram_content_publish"]}}
    session = _Session([("me/accounts", 400, {"error": {"message": "not a user token", "code": 100}}),
                        ("/me", 200, page), ("debug_token", 200, expiring)])
    saved = instagram_auth.connect(settings, "pasted-page-token", session=session)  # type: ignore[arg-type]
    assert saved.access_token == "pasted-page-token" and saved.expires_at == "2100-01-01T00:00:00Z"
    assert saved.days_left() > 1000
    assert InstagramToken(access_token="x", ig_user_id="1", username="u", expires_at="2020-01-01T00:00:00Z").days_left() < 0


def test_connect_without_a_configured_profile_takes_the_only_one_and_refuses_a_choice(project):
    settings = make_settings(project)
    assert settings.instagram.username == ""  # ships empty: each installation sets its own profile (or not)
    only = {"data": [PAGES["data"][1]]}
    session = _Session([("me/accounts", 200, only), ("debug_token", 200, SCOPES)])
    saved = instagram_auth.connect(settings, "t", session=session)  # type: ignore[arg-type]
    assert (saved.username, saved.access_token) == ("Sua_Marca", "page-token-sua-marca")
    instagram_auth.forget_token(settings)
    with pytest.raises(InstagramAuthError, match="mais de um perfil"):
        instagram_auth.connect(settings, "t", session=_Session([("me/accounts", 200, PAGES)]))  # type: ignore[arg-type]
    assert instagram_auth.load_token(settings) is None


def test_service_line_ships_switched_off(project, clip):
    settings = make_settings(project)
    assert settings.instagram.service_footer == "" and settings.app.service_cta == ""
    record = StandaloneStore(settings).create(clip, title="É dia de bolo", description="Domingo, 17h30.")
    caption = instagram_caption_text(settings, record)
    assert caption.endswith(settings.instagram.caption_footer) and "na sua empresa" not in caption


# ------------------------------------------------------------------------------------------- app and CLI


def test_app_steps_status_and_cli(project, clip, vertical, monkeypatch):
    settings = make_settings(project, mode="STAGING")
    steps = build_steps("standalone_instagram", "AV001", settings, {"operator": "Equipe"})
    assert steps[0] == ["standalone-instagram-approve", "--standalone-id", "AV001", "--by", "Equipe"]
    assert steps[1][:3] == ["standalone-instagram", "--standalone-id", "AV001"] and "pipeline.enable_upload=true" in steps[1]
    assert build_steps("standalone_instagram_again", "AV001", settings, {})[0][0] == "standalone-instagram"

    monkeypatch.setenv("KSF_PROJECT_ROOT", str(project))
    assert main(["standalone-add", "--mock", "--file", str(clip), "--title", "É dia de bolo", "--by", "Equipe"]) == 0
    caption = project / "legenda.txt"
    caption.write_text("É DIA DE BOLO! 💚\n\nCurte, segue o perfil e compartilha.\n\n#Receitas #BoloCaseiro", encoding="utf-8")
    assert main(["standalone-reels", "--mock", "--standalone-id", "AV001", "--file", str(vertical),
                 "--caption-file", str(caption), "--cover-seconds", "2", "--by", "Equipe"]) == 0
    live = ["--mode", "STAGING", "--set", "pipeline.enable_upload=true", "--set", "instagram.poll_seconds=0"]
    assert main(["standalone-instagram", "--mock", "--standalone-id", "AV001"]) == 1  # DEV never publishes
    assert main(["standalone-instagram", "--mock", "--standalone-id", "AV001", *live]) == 1  # not approved yet
    assert main(["standalone-instagram-approve", "--mock", "--standalone-id", "AV001", "--by", "Equipe"]) == 0
    assert main(["standalone-instagram", "--mock", "--standalone-id", "AV001", *live]) == 0
    record = StandaloneStore(settings).load("AV001")
    assert record.instagram_state == "PUBLISHED" and record.instagram_approved_by == "Equipe"
    assert _profile(settings)["media"][0]["caption"].startswith("É DIA DE BOLO! 💚")
    assert main(["instagram-status", "--mock"]) == 0
    assert main(["instagram-auth"]) == 1  # no token given: nothing in argv, nothing stored

    jobs = JobStore(settings)
    monkeypatch.setattr(jobs, "ensure_worker", lambda: False)
    jobs.enqueue("standalone_instagram_again", "AV001")
    assert services.standalone_job(jobs, "AV001") is None  # Instagram tasks never disturb the YouTube status
    assert services.instagram_job(jobs, "AV001").action == "standalone_instagram_again"
    assert services.instagram_status(record, None, connected=True).key == "published"
    assert services.instagram_actions(services.instagram_status(record, None, True))[0].key == "open_instagram"


def test_status_tells_what_to_do_next(project, clip):
    settings = make_settings(project)
    store = StandaloneStore(settings)
    record = store.create(clip, title="É dia de bolo")
    assert services.instagram_status(record, None, connected=False).key == "disconnected"
    assert services.instagram_actions(services.instagram_status(record, None, False)) == []
    ready = services.instagram_status(record, None, connected=True)
    assert ready.key == "ready" and services.instagram_actions(ready)[0].key == "standalone_instagram"
    record.instagram_state = "PROCESSING"
    resume = services.instagram_status(record, None, connected=True)
    assert resume.key == "resume" and services.instagram_actions(resume)[0].key == "standalone_instagram_again"
    assert services.instagram_connected(settings)  # mock profile
    real = make_settings(project).model_copy(update={"providers": settings.providers.model_copy(update={"instagram": "instagram"})})
    assert not services.instagram_connected(real)


def test_instagram_panel_in_the_app(app_project: Path, clip, vertical):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    page = "from kids_story_factory.app import pages\npages.standalone()\n"
    settings = make_settings(app_project)
    store = StandaloneStore(settings)
    record = store.create(clip, title="É dia de bolo", tags=["Receitas"])
    set_reels(store, record.id, vertical)
    at = AppTest.from_string(page, default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Instagram (Reels)" in e.label for e in at.expander)
    assert any("versão em pé anexada" in m.value and "180×320" in m.value for m in at.markdown)
    assert "💾 Salvar para o Instagram" in [b.label for b in at.button]
    at.button(key="ig-AV001-standalone_instagram").click().run()
    assert not at.exception, [e.value for e in at.exception]
    post = next(b for b in at.button if b.label == "📸 Postar agora")
    assert post.disabled  # stays blocked until "assisti e li a legenda" is ticked
    assert any("não tem modo privado" in w.value for w in at.warning)

    record = store.require(record.id)
    record.instagram_media_id, record.instagram_state = "MOCKMEDIA0001", "PUBLISHED"
    record.instagram_url = "https://www.instagram.com/reel/MOCKMEDIA0001/"
    store.save(record)
    done = AppTest.from_string(page, default_timeout=120)
    done.run()
    assert not done.exception, [e.value for e in done.exception]
    assert any("Publicado no Instagram" in e.label for e in done.expander)
    assert "Postar no Instagram" not in [b.label for b in done.button]


def test_connections_page_offers_the_instagram_connection(app_project: Path):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string("from kids_story_factory.app import pages\npages.connections()\n", default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any(e.label.startswith("📸 Conectar o Instagram") for e in at.expander)
    assert any("ainda não está conectado" in m.value for m in at.markdown)
    assert "🔗 Conectar" in [b.label for b in at.button]
