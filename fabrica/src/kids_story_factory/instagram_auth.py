"""Instagram connection: turn a token pasted by the owner into the Page token the app publishes with.

The profile must be a professional Instagram account linked to a Facebook Page. The owner generates a user token
with the publishing permissions (docs/instagram.md) and pastes it once in the app; from it we find the Page of the
configured profile and keep that Page's token in secrets/ (git-ignored):

    pasted user token --(app id + secret, optional)--> long-lived user token (60 days)
    GET /me/accounts  -> the Page linked to @username -> Page token (does not expire when it comes from a
                                                          long-lived user token) + Instagram user id

A token pasted for any other profile is refused: the app only ever posts to `instagram.username`. When that
setting is empty, the token must reach exactly one professional profile, and that one is used.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests
from pydantic import BaseModel, Field

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger, register_secrets
from kids_story_factory.utils import atomic_write_json, read_json, utc_now_iso

logger = get_logger(__name__)
REQUIRED_SCOPES = ("instagram_basic", "instagram_content_publish")
# What the user token must hold for the Page and its Instagram profile to show up at all
NEEDED_PERMISSIONS = ("instagram_basic", "instagram_content_publish", "pages_show_list", "pages_read_engagement")
ISO = "%Y-%m-%dT%H:%M:%SZ"


class InstagramAuthError(RuntimeError):
    """A plain-language reason the connection could not be made (shown to the operator as it is)."""


class InvalidTokenError(InstagramAuthError):
    """Meta says the token itself is invalid or expired: nothing else is worth trying with it."""


class InstagramToken(BaseModel):
    access_token: str
    ig_user_id: str
    username: str
    page_id: str = ""
    page_name: str = ""
    expires_at: str | None = None  # ISO UTC; None = the token does not expire
    scopes: list[str] = Field(default_factory=list)
    saved_at: str = Field(default_factory=utc_now_iso)

    def days_left(self, now: datetime | None = None) -> float | None:
        if not self.expires_at:
            return None
        end = datetime.strptime(self.expires_at, ISO).replace(tzinfo=UTC)
        return (end - (now or datetime.now(UTC))).total_seconds() / 86400


def token_file(settings: Settings) -> Path:
    return settings.path(settings.instagram.token_path)


def load_token(settings: Settings) -> InstagramToken | None:
    path = token_file(settings)
    if not path.exists():
        return None
    try:
        token = InstagramToken.model_validate(read_json(path))
    except (ValueError, OSError):
        return None
    register_secrets([token.access_token])  # never reaches a log sink
    return token


def save_token(settings: Settings, token: InstagramToken) -> InstagramToken:
    path = token_file(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, token.model_dump(mode="json"))
    register_secrets([token.access_token])
    return token


def forget_token(settings: Settings) -> bool:
    path = token_file(settings)
    if not path.exists():
        return False
    path.unlink()
    return True


# ----------------------------------------------------------------------------------------------------- connect


def _clean(username: str) -> str:
    return username.strip().lstrip("@").lower()


def _get(session: requests.Session, settings: Settings, path: str, *, token: str | None = None,
         params: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = settings.instagram
    url = f"{cfg.graph_host.rstrip('/')}/{cfg.api_version}/{path.lstrip('/')}"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = session.get(url, params=params, headers=headers, timeout=cfg.request_timeout_seconds)
    except requests.RequestException as exc:
        raise InstagramAuthError("Sem conexão com a Meta. Verifique a internet e tente de novo.") from exc
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code != 200 or not isinstance(body, dict) or isinstance(body.get("error"), dict):
        error = body.get("error", {}) if isinstance(body, dict) else {}
        if error.get("code") == 190:
            raise InvalidTokenError("A Meta recusou o token: ele é inválido ou já expirou. Gere um token novo e cole de novo.")
        detail = str(error.get("message") or f"HTTP {response.status_code}")[:200]
        raise InstagramAuthError(f"A Meta recusou o pedido: {detail}")
    return body


def _candidate(page: dict[str, Any], token: str) -> dict[str, Any] | None:
    account = page.get("instagram_business_account")
    if not isinstance(account, dict) or not account.get("id"):
        return None
    return {"page_id": str(page.get("id", "")), "page_name": page.get("name", ""), "token": token,
            "ig_user_id": str(account["id"]), "username": account.get("username", "")}


def _profiles(http: requests.Session, settings: Settings, token: str) -> list[dict[str, Any]]:
    """Every Instagram profile the token reaches, each with the token of its Page. Raises when there is none."""
    fields = "id,name,instagram_business_account{id,username}"
    try:  # a user token lists the Pages it manages, each with its own token
        pages = _get(http, settings, "me/accounts", token=token, params={"fields": fields + ",access_token", "limit": 100})
    except InvalidTokenError:
        raise
    except InstagramAuthError:
        pages = None  # a Page token has no /me/accounts: it answers /me as the Page itself
    if pages is None:
        try:
            found = [_candidate(_get(http, settings, "me", token=token, params={"fields": fields}), token)]
        except InvalidTokenError:
            raise
        except InstagramAuthError:
            found = []
    else:
        found = [_candidate(page, str(page.get("access_token") or "")) for page in pages.get("data") or []]
    candidates = [c for c in found if c and c["token"]]
    if candidates:
        return candidates
    # the usual cause with a user token: the Meta window was closed before accepting the permissions
    refused = _refused_permissions(http, settings, token) if pages is not None else []
    if refused:
        raise InstagramAuthError(
            "A Meta não liberou estas permissões para o token: " + ", ".join(refused) + ". Gere o token de novo e, "
            "na janela da Meta, aceite as permissões e marque a Página e o perfil do Instagram.")
    raise InstagramAuthError(
        "Este token não enxerga nenhum perfil do Instagram. Confira se o perfil é profissional, se está ligado "
        "a uma Página do Facebook e se você marcou a Página e o perfil ao gerar o token.")


def connect(settings: Settings, pasted_token: str, *, app_id: str | None = None, app_secret: str | None = None,
            session: requests.Session | None = None) -> InstagramToken:
    """Validate a pasted token against the configured profile and store the Page token. Raises InstagramAuthError."""
    token = pasted_token.strip()
    if not token:
        raise InstagramAuthError("Cole o token de acesso gerado no painel da Meta.")
    http = session or requests.Session()
    app_id = (app_id or settings.secrets.instagram_app_id or "").strip()
    secret = (app_secret or "").strip() or (settings.secrets.instagram_app_secret.get_secret_value()
                                           if settings.secrets.instagram_app_secret else "")
    register_secrets([token, secret])

    if app_id and secret:  # 1-hour user token -> 60 days; the Page token derived from it does not expire
        body = _get(http, settings, "oauth/access_token", params={
            "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret,
            "fb_exchange_token": token})
        token = str(body.get("access_token") or token)
        register_secrets([token])

    candidates = _profiles(http, settings, token)
    wanted = _clean(settings.instagram.username)
    seen = ", ".join("@" + c["username"] for c in candidates if c["username"]) or "nenhum"
    if wanted:
        chosen = next((c for c in candidates if _clean(c["username"]) == wanted), None)
        if chosen is None:
            raise InstagramAuthError(f"O token é de outro perfil ({seen}). O aplicativo só publica em @{wanted}.")
    elif len(candidates) == 1:
        chosen = candidates[0]
    else:
        raise InstagramAuthError(f"O token dá acesso a mais de um perfil ({seen}). Escreva o nome do perfil certo em "
                                 "instagram.username (config/settings.yaml) e conecte de novo.")
    register_secrets([chosen["token"]])

    expires_at, scopes = _inspect(http, settings, chosen["token"], app_id, secret)
    missing = [s for s in REQUIRED_SCOPES if scopes and s not in scopes]
    if missing:
        raise InstagramAuthError("Faltou permissão no token: " + ", ".join(missing)
                                 + ". Gere outro marcando essas permissões.")
    saved = save_token(settings, InstagramToken(
        access_token=chosen["token"], ig_user_id=chosen["ig_user_id"], username=chosen["username"],
        page_id=chosen["page_id"], page_name=chosen["page_name"], expires_at=expires_at, scopes=scopes))
    logger.info("Instagram connected to @%s (page %s)", saved.username, saved.page_name)
    return saved


def _refused_permissions(session: requests.Session, settings: Settings, token: str) -> list[str]:
    """Needed permissions the user token does not hold (declined in the Meta window or never asked). Best effort."""
    try:
        rows = _get(session, settings, "me/permissions", token=token).get("data")
    except InstagramAuthError:
        return []
    if not isinstance(rows, list):
        return []
    granted = {str(r.get("permission")) for r in rows if isinstance(r, dict) and r.get("status") == "granted"}
    return [p for p in NEEDED_PERMISSIONS if p not in granted]


def _inspect(session: requests.Session, settings: Settings, token: str, app_id: str, secret: str,
             ) -> tuple[str | None, list[str]]:
    """(expiry, scopes) from /debug_token. Best effort: an unreadable answer means 'unknown', not 'refused'."""
    inspector = f"{app_id}|{secret}" if app_id and secret else token
    try:
        data = _get(session, settings, "debug_token", token=inspector, params={"input_token": token}).get("data") or {}
    except InstagramAuthError:
        return None, []
    expires = int(data.get("expires_at") or 0)
    expires_at = datetime.fromtimestamp(expires, UTC).strftime(ISO) if expires > 0 else None
    return expires_at, [str(s) for s in data.get("scopes") or []]
