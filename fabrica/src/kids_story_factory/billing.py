"""Billing audit: amounts charged as reported by the providers themselves (no estimates).

ElevenLabs: GET /v1/usage/character-stats (metric=credits and metric=fiat_units_spent, in cents) plus
            GET /v1/history (credits charged per request_id) -> exact cost per request = credits x account rate.
OpenAI:     GET /v1/organization/costs (needs an Admin key / scope api.usage.read in OPENAI_ADMIN_KEY).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import requests

from kids_story_factory.config import Settings
from kids_story_factory.database import Database
from kids_story_factory.pipeline.checkpoints import ManifestStore
from kids_story_factory.utils import utc_now_iso


def period_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


@dataclass
class ElevenLabsBilling:
    start: datetime
    end: datetime
    credits: float
    usd: float
    usd_by_model: dict[str, float]
    credits_by_model: dict[str, float]
    request_credits: dict[str, int] = field(default_factory=dict)  # request_id -> credits charged

    @property
    def usd_per_1k_credits(self) -> float:
        return round(self.usd / self.credits * 1000, 6) if self.credits else 0.0


@dataclass
class OpenAIBilling:
    start: datetime
    end: datetime
    usd: float
    by_line_item: dict[str, float]


class BillingUnavailable(RuntimeError):
    pass


def _el_headers(settings: Settings) -> dict[str, str]:
    if not settings.secrets.elevenlabs_api_key:
        raise BillingUnavailable("ELEVENLABS_API_KEY is not configured")
    return {"xi-api-key": settings.secrets.elevenlabs_api_key.get_secret_value()}


def _el_stats(settings: Settings, metric: str, start: datetime, end: datetime) -> dict[str, float]:
    response = requests.get(
        f"{settings.elevenlabs.base_url}/v1/usage/character-stats", headers=_el_headers(settings), timeout=60,
        params={"start_unix": int(start.timestamp() * 1000), "end_unix": int(end.timestamp() * 1000),
                "metric": metric, "breakdown_type": "model"})
    if response.status_code != 200:
        raise BillingUnavailable(f"ElevenLabs usage stats HTTP {response.status_code}: {response.text[:200]}")
    return {model: float(sum(values)) for model, values in (response.json().get("usage") or {}).items()}


def elevenlabs_history_credits(settings: Settings, start: datetime, end: datetime) -> dict[str, int]:
    credits: dict[str, int] = {}
    cursor = None
    while True:
        params: dict[str, Any] = {"page_size": 1000}
        if cursor:
            params["start_after_history_item_id"] = cursor
        response = requests.get(f"{settings.elevenlabs.base_url}/v1/history", headers=_el_headers(settings),
                                params=params, timeout=60)
        if response.status_code != 200:
            raise BillingUnavailable(f"ElevenLabs history HTTP {response.status_code}")
        data = response.json()
        for item in data.get("history", []):
            when = datetime.fromtimestamp(item.get("date_unix", 0), UTC)
            if start <= when <= end and item.get("request_id"):
                change = (item.get("character_count_change_to") or 0) - (item.get("character_count_change_from") or 0)
                credits[item["request_id"]] = credits.get(item["request_id"], 0) + int(change)
        if not data.get("has_more"):
            return credits
        cursor = data.get("last_history_item_id")


def elevenlabs_billing(settings: Settings, start: datetime | None = None, end: datetime | None = None) -> ElevenLabsBilling:
    start = start or period_start()
    end = end or datetime.now(UTC)
    credits = _el_stats(settings, "credits", start, end)
    cents = _el_stats(settings, "fiat_units_spent", start, end)
    return ElevenLabsBilling(
        start=start, end=end, credits=sum(credits.values()), usd=round(sum(cents.values()) / 100, 6),
        usd_by_model={k: round(v / 100, 6) for k, v in cents.items()}, credits_by_model=credits,
        request_credits=elevenlabs_history_credits(settings, start, end))


def _openai_admin_key(settings: Settings) -> str:
    key = os.environ.get("OPENAI_ADMIN_KEY", "").strip()
    if not key:
        from dotenv import dotenv_values

        key = (dotenv_values(settings.root / ".env").get("OPENAI_ADMIN_KEY") or "").strip()
    if not key:
        raise BillingUnavailable("OPENAI_ADMIN_KEY is not configured (OpenAI Costs API needs an Admin key)")
    return key


def _openai_pages(settings: Settings, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """All result rows of an organization usage/costs endpoint, each annotated with its bucket start_time."""
    key = _openai_admin_key(settings)
    rows: list[dict[str, Any]] = []
    page: str | None = None
    while True:
        query = {"limit": 180, **params}
        if page:
            query["page"] = page
        response = requests.get(f"https://api.openai.com/v1/organization/{path}", timeout=90, params=query,
                                headers={"Authorization": f"Bearer {key}"})
        if response.status_code != 200:
            raise BillingUnavailable(f"OpenAI {path} HTTP {response.status_code}: {response.text[:200]}")
        payload = response.json()
        for bucket in payload.get("data", []):
            for result in bucket.get("results", []):
                rows.append({"bucket_start": bucket.get("start_time"), **result})
        if not payload.get("has_more"):
            return rows
        page = payload.get("next_page")


# Costs API line item suffix -> Usage API (completions) token field
LINE_ITEM_FIELDS = {
    "input": "input_uncached_tokens",
    "cached input": "input_cached_tokens",
    "cache writes": "input_cache_write_tokens",
    "output": "output_tokens",
    "text, input": "input_text_tokens",
    "text, cached input": "input_cached_text_tokens",
    "image, input": "input_image_tokens",
    "image, cached input": "input_cached_image_tokens",
    "image, output": "output_image_tokens",
}


def parse_line_item(line_item: str) -> tuple[str, str]:
    """'gpt-5.6-terra, cache writes' -> ('gpt-5.6-terra', 'cache writes');
    'gpt-image-2.5-sunburst image, output' -> ('gpt-image-2.5-sunburst', 'image, output')."""
    head, _, tail = line_item.partition(", ")
    if " " in head:
        model, kind = head.rsplit(" ", 1)
        return model, f"{kind}, {tail}"
    return head, tail


@dataclass
class OpenAIStoryCosts:
    project_id: str
    billed_usd: float
    per_story_usd: dict[str, float]
    per_story_requests: dict[str, int]
    outside_usd: float
    outside_rows: list[dict[str, Any]]
    rates_per_1m: dict[str, float]
    unpriced_usd: float  # billed lines without token usage (e.g. moderation), not attributable per minute


def openai_story_costs(settings: Settings, db: Database, start: datetime | None = None,
                       end: datetime | None = None) -> OpenAIStoryCosts:
    """Exact OpenAI cost per story from the provider's own data.

    1. Costs API (daily, per project and line item) + Usage API (per minute, per model, per token type)
       -> real unit price per line item = billed amount / tokens of that type, per day.
    2. Cost of each usage minute = its tokens x those prices (sums exactly to the bill).
    3. Each minute is attributed to the story whose pipeline call (same model) happened at that time;
       minutes with no matching pipeline call are reported as usage outside the app.
    """
    start = start or period_start()
    end = end or datetime.now(UTC)
    window = {"start_time": int(start.timestamp()), "end_time": int(end.timestamp())}
    calls = [(datetime.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp(),
              r["story_id"], r["model"]) for r in db._query(
        "SELECT created_at, story_id, model FROM api_usage WHERE provider = 'openai' AND cached = 0 AND units > 0 "
        "AND created_at >= ?", (start.strftime("%Y-%m-%dT%H:%M:%SZ"),))]
    usage = _openai_pages(settings, "usage/completions", {**window, "bucket_width": "1m",
                                                          "group_by": ["model", "project_id"]})

    def nearest_story(minute: int, model: str) -> str | None:
        candidates = [(abs(t - (minute + 30)), sid) for t, sid, m in calls if m == model and -120 <= t - minute <= 180]
        return min(candidates)[1] if candidates else None

    matches: dict[str, int] = {}
    for row in usage:
        if nearest_story(row["bucket_start"], row.get("model") or ""):
            matches[row.get("project_id") or ""] = matches.get(row.get("project_id") or "", 0) + 1
    if not matches:
        raise BillingUnavailable("no OpenAI usage matches pipeline calls in this period")
    project = max(matches, key=matches.get)

    # The daily Costs API only reports a day whose whole bucket fits in the window: end at the next midnight.
    day_end = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1)
    costs_window = {"start_time": window["start_time"], "end_time": int(day_end.timestamp())}
    costs = [c for c in _openai_pages(settings, "costs", {**costs_window, "bucket_width": "1d",
                                                         "group_by": ["line_item", "project_id"]})
             if c.get("project_id") == project]
    day = 86400
    billed_by_day_line: dict[tuple[int, str], float] = {}
    for c in costs:
        key = (int(c["bucket_start"]) // day, c.get("line_item") or "")
        billed_by_day_line[key] = billed_by_day_line.get(key, 0.0) + float((c.get("amount") or {}).get("value") or 0)
    if not sum(billed_by_day_line.values()):
        raise BillingUnavailable(f"OpenAI Costs API returned no charges for {project} yet")
    project_usage = [u for u in usage if u.get("project_id") == project]
    tokens_by_day_line: dict[tuple[int, str], float] = {}
    for (day_index, line_item) in billed_by_day_line:
        model, kind = parse_line_item(line_item)
        field_name = LINE_ITEM_FIELDS.get(kind)
        if not field_name:
            continue
        tokens_by_day_line[(day_index, line_item)] = float(sum(
            u.get(field_name) or 0 for u in project_usage
            if u.get("model") == model and int(u["bucket_start"]) // day == day_index))
    rates = {k: (billed_by_day_line[k] / q) for k, q in tokens_by_day_line.items() if q}
    unpriced = sum(v for k, v in billed_by_day_line.items() if v and k not in rates)

    per_story: dict[str, float] = {}
    requests_count: dict[str, int] = {}
    outside_usd, outside_rows = 0.0, []
    for row in project_usage:
        day_index = int(row["bucket_start"]) // day
        cost = 0.0
        for (d, line_item), rate in rates.items():
            model, kind = parse_line_item(line_item)
            if d == day_index and model == row.get("model"):
                cost += (row.get(LINE_ITEM_FIELDS[kind]) or 0) * rate
        story = nearest_story(row["bucket_start"], row.get("model") or "")
        if story is None:
            outside_usd += cost
            outside_rows.append({"minute": datetime.fromtimestamp(row["bucket_start"], UTC).strftime("%Y-%m-%d %H:%M"),
                                 "model": row.get("model"), "requests": row.get("num_model_requests"),
                                 "usd": round(cost, 6)})
        else:
            per_story[story] = per_story.get(story, 0.0) + cost
            requests_count[story] = requests_count.get(story, 0) + int(row.get("num_model_requests") or 0)
    return OpenAIStoryCosts(
        project_id=project, billed_usd=round(sum(billed_by_day_line.values()), 6),
        per_story_usd={k: round(v, 6) for k, v in sorted(per_story.items())}, per_story_requests=requests_count,
        outside_usd=round(outside_usd, 6), outside_rows=outside_rows,
        rates_per_1m={f"{line} (day {d})": round(r * 1e6, 4) for (d, line), r in rates.items()},
        unpriced_usd=round(unpriced, 6))


def _shares(values: list[float], fallback: list[float]) -> list[float]:
    """Weights that sum to 1: proportional to values, or to fallback (e.g. units) when values are all zero."""
    for weights in (values, fallback, [1.0] * len(values)):
        total = sum(weights)
        if total:
            return [w / total for w in weights]
    return []


def apply_openai_story_costs(settings: Settings, db: Database, result: OpenAIStoryCosts,
                             start: datetime | None = None) -> dict[str, Any]:
    """Make each story's OpenAI cost equal to its provider-derived amount (split across the story's rows
    proportionally to their recorded cost, or to their units if nothing was recorded)."""
    start = start or period_start()
    store = ManifestStore(settings)
    updated = 0
    for story_id, target in result.per_story_usd.items():
        rows = db._query("SELECT id, cost_usd, units FROM api_usage WHERE provider = 'openai' AND story_id = ? "
                         "AND created_at >= ?", (story_id, start.strftime("%Y-%m-%dT%H:%M:%SZ")))
        shares = _shares([float(r["cost_usd"] or 0) for r in rows], [float(r["units"] or 0) for r in rows])
        with db.transaction() as conn:
            for row, share in zip(rows, shares, strict=True):
                conn.execute("UPDATE api_usage SET cost_usd = ?, estimated = 0 WHERE id = ?",
                             (round(target * share, 8), row["id"]))
                updated += 1
        manifest = store.load(story_id)
        if manifest is not None:
            items = [i for i in manifest.cost.items if i.provider == "openai"]
            for item, share in zip(items, _shares([i.usd for i in items], [float(i.units or 0) for i in items]),
                                   strict=True):
                item.usd = round(target * share, 8)
                item.estimated = False
            manifest.cost.total_usd = round(sum(i.usd for i in manifest.cost.items), 6)
            store.save(manifest)
        _sync_story_total(db, story_id)
    return {"rows_updated": updated, "stories": result.per_story_usd}


def openai_billing(settings: Settings, start: datetime | None = None, end: datetime | None = None) -> OpenAIBilling:
    key = _openai_admin_key(settings)
    start = start or period_start()
    end = end or datetime.now(UTC)
    totals: dict[str, float] = {}
    page: str | None = None
    while True:
        params: dict[str, Any] = {"start_time": int(start.timestamp()), "end_time": int(end.timestamp()),
                                  "group_by": "line_item", "limit": 180}
        if page:
            params["page"] = page
        response = requests.get("https://api.openai.com/v1/organization/costs", timeout=60, params=params,
                                headers={"Authorization": f"Bearer {key}"})
        if response.status_code != 200:
            raise BillingUnavailable(f"OpenAI Costs API HTTP {response.status_code}: {response.text[:200]}")
        payload = response.json()
        for bucket in payload.get("data", []):
            for result in bucket.get("results", []):
                item = result.get("line_item") or "total"
                totals[item] = totals.get(item, 0.0) + float((result.get("amount") or {}).get("value") or 0)
        if not payload.get("has_more"):
            break
        page = payload.get("next_page")
    return OpenAIBilling(start=start, end=end, usd=round(sum(totals.values()), 6), by_line_item=totals)


# ------------------------------------------------------------------------------------------- reconciliation


def recorded_totals(db: Database, start: datetime) -> dict[str, float]:
    rows = db._query("SELECT provider, COALESCE(SUM(cost_usd), 0) AS usd FROM api_usage WHERE created_at >= ? "
                     "GROUP BY provider", (start.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    return {r["provider"]: round(float(r["usd"]), 6) for r in rows}


def apply_elevenlabs_billing(settings: Settings, db: Database, billing: ElevenLabsBilling) -> dict[str, Any]:
    """Rewrite pipeline ElevenLabs costs as credits charged (from ElevenLabs history) x the account's real rate."""
    rate = billing.usd_per_1k_credits / 1000
    rows = db._query("SELECT id, story_id, request_id, units FROM api_usage WHERE provider = 'elevenlabs' "
                     "AND created_at >= ?", (billing.start.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    updated, per_story = 0, {}
    with db.transaction() as conn:
        for row in rows:
            credits = billing.request_credits.get(row["request_id"] or "", row["units"] or 0)
            cost = round(credits * rate, 6)
            conn.execute("UPDATE api_usage SET units = ?, cost_usd = ?, estimated = 0 WHERE id = ?",
                         (credits, cost, row["id"]))
            per_story[row["story_id"]] = per_story.get(row["story_id"], 0.0) + cost
            updated += 1
    store = ManifestStore(settings)
    for story_id in per_story:
        manifest = store.load(story_id)
        if manifest is None:
            continue
        el_items = [i for i in manifest.cost.items if i.provider == "elevenlabs"]
        for item in el_items:
            item.usd = round(item.units * rate, 6)
            item.estimated = False
        manifest.cost.total_usd = round(sum(i.usd for i in manifest.cost.items), 6)
        store.save(manifest)
        _sync_story_total(db, story_id)
    return {"rows_updated": updated, "usd_per_1k_credits": billing.usd_per_1k_credits,
            "pipeline_usd": round(sum(per_story.values()), 6)}


def _sync_story_total(db: Database, story_id: str) -> None:
    total = db.story_cost(story_id)
    db.upsert_story(story_id, estimated_cost=round(total, 4))


def audit(settings: Settings, db: Database, apply: bool = False) -> dict[str, Any]:
    """Compare what each provider billed this month with what the app recorded; optionally correct the app."""
    start = period_start()
    report: dict[str, Any] = {"period_start": start.strftime("%Y-%m-%d"), "checked_at": utc_now_iso(),
                              "recorded_before": recorded_totals(db, start)}
    try:
        el = elevenlabs_billing(settings, start)
        report["elevenlabs"] = {"billed_usd": el.usd, "credits": el.credits, "usd_per_1k_credits": el.usd_per_1k_credits,
                                "usd_by_model": el.usd_by_model, "credits_by_model": el.credits_by_model}
        pipeline_ids = {r["request_id"] for r in db._query(
            "SELECT request_id FROM api_usage WHERE provider='elevenlabs' AND request_id IS NOT NULL")}
        outside = sum(c for rid, c in el.request_credits.items() if rid not in pipeline_ids)
        report["elevenlabs"]["credits_outside_pipeline"] = outside
        report["elevenlabs"]["usd_outside_pipeline"] = round(outside * el.usd_per_1k_credits / 1000, 6)
        if apply:
            report["elevenlabs"]["applied"] = apply_elevenlabs_billing(settings, db, el)
    except BillingUnavailable as exc:
        report["elevenlabs"] = {"error": str(exc)}
    try:
        stories = openai_story_costs(settings, db, start)
        recorded = report["recorded_before"].get("openai", 0.0)
        report["openai"] = {
            "project_id": stories.project_id, "billed_usd": stories.billed_usd,
            "per_story_usd": stories.per_story_usd, "per_story_requests": stories.per_story_requests,
            "usd_outside_pipeline": stories.outside_usd, "outside_rows": stories.outside_rows,
            "unpriced_usd": stories.unpriced_usd, "rates_per_1m_tokens": stories.rates_per_1m,
            "recorded_usd": recorded, "difference_usd": round(stories.billed_usd - recorded, 6),
        }
        if apply:
            report["openai"]["applied"] = apply_openai_story_costs(settings, db, stories, start)
    except BillingUnavailable as exc:
        report["openai"] = {"error": str(exc)}
    report["recorded_after"] = recorded_totals(db, start)
    audit_dir = settings.path("data/billing_audits")
    audit_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (audit_dir / f"audit_{stamp}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str),
                                                   encoding="utf-8")
    report["saved_to"] = str(Path("data/billing_audits") / f"audit_{stamp}.json")
    return report
