"""Números do YouTube de todos os vídeos publicados pela fábrica, em JSON (só leitura).

Usa o mesmo caminho do app (página "Desempenho"): `kids_story_factory.youtube.analytics.fetch`.
Rodar com o Python da fábrica, a partir da pasta `fabrica/` (Linux/macOS: `.venv/bin/python`):

    .venv/Scripts/python.exe ../.claude/scripts/youtube_report.py [--days 30]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kids_story_factory.config import load_settings
from kids_story_factory.youtube import analytics


def published_videos(manifests: Path) -> dict[str, dict]:
    videos: dict[str, dict] = {}
    for path in sorted(manifests.glob("*.json")):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        video_id = (manifest.get("youtube") or {}).get("video_id")
        if video_id:
            videos[video_id] = {"story_id": manifest.get("story_id") or path.stem,
                                "content_type": manifest.get("content_type", "")}
    return videos


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    settings = load_settings()
    if analytics.missing_scope(settings):
        print(json.dumps({"error": "falta o acesso aos números do YouTube (rodar youtube-auth)"}))
        return 1
    videos = published_videos(Path("data/manifests"))
    if not videos:
        print(json.dumps({"error": "nenhum vídeo publicado nos manifests"}))
        return 1
    report = analytics.fetch(settings, list(videos), days=args.days)
    if not report.ok:
        print(json.dumps({"error": report.error[:500]}, ensure_ascii=False))
        return 1
    print(json.dumps({
        "covers_through": str(report.covers_through) if report.covers_through else None,
        "videos": [{
            **videos.get(v.video_id, {}), "video_id": v.video_id, "title": v.title,
            "published_at": v.published_at, "views": v.views, "public_views": v.public_views,
            "minutes_watched": v.minutes_watched, "average_seconds": v.average_seconds,
            "average_percentage": v.average_percentage, "likes": v.likes, "shares": v.shares,
            "subscribers_gained": v.subscribers_gained, "sources": v.sources,
        } for v in report.videos],
        "daily_views": [[str(day), views] for day, views in report.daily],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
