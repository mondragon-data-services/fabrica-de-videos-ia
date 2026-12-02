"""YouTube Analytics reads, translated into plain numbers the app can show without interpretation.

Analytics finishes a day's data with a delay (about two days), so every report carries the last day
it actually covers: a video published after that day has no data yet, which is NOT the same as
having no audience. `Report.covers_through` exists so the page can say that out loud.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger
from kids_story_factory.youtube.auth import load_credentials

logger = get_logger(__name__)

ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"

# How each traffic source is named for the operator. Keys are YouTube's insightTrafficSourceType.
TRAFFIC_LABELS = {
    "RELATED_VIDEO": "Sugerido ao lado de outro vídeo",
    "YT_SEARCH": "Busca do YouTube",
    "YT_CHANNEL": "Página do canal",
    "SUBSCRIBER": "Feed dos inscritos",
    "NOTIFICATION": "Notificação",
    "PLAYLIST": "Playlist",
    "YT_PLAYLIST_PAGE": "Página de playlist",
    "END_SCREEN": "Tela final de outro vídeo",
    "ANNOTATION": "Card dentro de outro vídeo",
    "EXT_URL": "Link de fora do YouTube",
    "NO_LINK_OTHER": "Acesso direto",
    "NO_LINK_EMBEDDED": "Vídeo incorporado em outro site",
    "YT_OTHER_PAGE": "Outras páginas do YouTube",
    "SHORTS": "Feed de Shorts",
    "HASHTAGS": "Hashtags",
    "PRODUCT_PAGE": "Página de produto",
    "SOUND_PAGE": "Página de som",
    "VIDEO_REMIXES": "Remixes",
    "CAMPAIGN_CARD": "Campanha",
    "ADVERTISING": "Anúncio",
}


def traffic_label(code: str) -> str:
    return TRAFFIC_LABELS.get(code, code.replace("_", " ").capitalize())


@dataclass
class VideoStats:
    """One video's lifetime numbers, as far as Analytics has processed."""

    video_id: str
    views: int = 0
    minutes_watched: int = 0
    average_seconds: int = 0
    average_percentage: float = 0.0
    likes: int = 0
    shares: int = 0
    subscribers_gained: int = 0
    public_views: int = 0
    published_at: str = ""
    title: str = ""
    sources: list[tuple[str, int]] = field(default_factory=list)

    @property
    def has_data(self) -> bool:
        return self.views > 0

    @property
    def pending_views(self) -> int:
        """Views the public counter already shows but Analytics has not processed yet."""
        return max(0, self.public_views - self.views)


@dataclass
class Report:
    covers_through: date | None
    videos: list[VideoStats]
    daily: list[tuple[date, int]]
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def with_data(self) -> list[VideoStats]:
        return [v for v in self.videos if v.has_data]


def _rows(response: dict[str, Any]) -> list[dict[str, Any]]:
    headers = [c["name"] for c in response.get("columnHeaders", [])]
    return [dict(zip(headers, row)) for row in response.get("rows", [])]


def _last_day_with_data(analytics: Any, today: date) -> date | None:
    """Analytics lags; walk back from today until a day reports something."""
    response = analytics.reports().query(
        ids="channel==MINE", startDate=(today - timedelta(days=30)).isoformat(),
        endDate=today.isoformat(), metrics="views", dimensions="day", sort="day").execute()
    days = [date.fromisoformat(r["day"]) for r in _rows(response)]
    return days[-1] if days else None


def fetch(settings: Settings, video_ids: list[str], *, days: int = 30) -> Report:
    """Lifetime stats per video plus the channel's daily views. Never raises: errors ride in Report.error."""
    if not video_ids:
        return Report(covers_through=None, videos=[], daily=[])
    try:
        from googleapiclient.discovery import build

        credentials = load_credentials(settings)
        analytics = build("youtubeAnalytics", "v2", credentials=credentials, cache_discovery=False)
        youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    except Exception as exc:  # noqa: BLE001 - surfaced as a friendly message by the page
        return Report(covers_through=None, videos=[], daily=[], error=str(exc))

    today = date.today()
    start = "2005-02-14"  # before YouTube existed: "lifetime"
    end = today.isoformat()

    try:
        covers_through = _last_day_with_data(analytics, today)

        public: dict[str, dict[str, Any]] = {}
        for chunk in (video_ids[i:i + 50] for i in range(0, len(video_ids), 50)):
            for item in youtube.videos().list(part="snippet,statistics", id=",".join(chunk)).execute()["items"]:
                public[item["id"]] = item

        videos: list[VideoStats] = []
        for video_id in video_ids:
            item = public.get(video_id, {})
            stats = VideoStats(
                video_id=video_id,
                public_views=int(item.get("statistics", {}).get("viewCount", 0) or 0),
                published_at=item.get("snippet", {}).get("publishedAt", ""),
                title=item.get("snippet", {}).get("title", ""))
            rows = _rows(analytics.reports().query(
                ids="channel==MINE", startDate=start, endDate=end,
                metrics=("views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
                         "likes,shares,subscribersGained"),
                filters=f"video=={video_id}").execute())
            if rows:
                row = rows[0]
                stats.views = int(row.get("views", 0))
                stats.minutes_watched = int(row.get("estimatedMinutesWatched", 0))
                stats.average_seconds = int(row.get("averageViewDuration", 0))
                stats.average_percentage = float(row.get("averageViewPercentage", 0.0))
                stats.likes = int(row.get("likes", 0))
                stats.shares = int(row.get("shares", 0))
                stats.subscribers_gained = int(row.get("subscribersGained", 0))
            if stats.views:
                stats.sources = [
                    (traffic_label(r["insightTrafficSourceType"]), int(r["views"]))
                    for r in _rows(analytics.reports().query(
                        ids="channel==MINE", startDate=start, endDate=end, metrics="views",
                        dimensions="insightTrafficSourceType", filters=f"video=={video_id}",
                        sort="-views").execute())
                    if int(r["views"]) > 0]
            videos.append(stats)

        daily = [(date.fromisoformat(r["day"]), int(r["views"])) for r in _rows(analytics.reports().query(
            ids="channel==MINE", startDate=(today - timedelta(days=days)).isoformat(),
            endDate=end, metrics="views", dimensions="day", sort="day").execute())]
        return Report(covers_through=covers_through, videos=videos, daily=daily)
    except Exception as exc:  # noqa: BLE001 - surfaced as a friendly message by the page
        logger.warning("YouTube Analytics read failed: %s", exc)
        return Report(covers_through=None, videos=[], daily=[], error=str(exc))


def missing_scope(settings: Settings) -> bool:
    return ANALYTICS_SCOPE not in settings.youtube.scopes
