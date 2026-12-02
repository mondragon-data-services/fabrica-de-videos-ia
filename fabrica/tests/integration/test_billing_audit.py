"""Billing audit against fake ElevenLabs/OpenAI billing APIs (exact math, no network)."""

from datetime import UTC, datetime

import pytest
from pydantic import SecretStr

from kids_story_factory import billing
from kids_story_factory.config import Secrets
from kids_story_factory.database import Database
from kids_story_factory.models import CostItem, Manifest
from kids_story_factory.pipeline.checkpoints import ManifestStore
from tests.conftest import make_settings

NOW = datetime.now(UTC)


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code, self.text = payload, status, str(payload)

    def json(self):
        return self.payload


def fake_get(url, headers=None, params=None, timeout=None):
    ts = int(NOW.timestamp())
    if url.endswith("/v1/usage/character-stats"):
        if params["metric"] == "credits":
            return FakeResponse({"time": [1], "usage": {"eleven_multilingual_v2": [1159.0], "eleven_v3": [4636.0]}})
        return FakeResponse({"time": [1], "usage": {"eleven_multilingual_v2": [42.1876], "eleven_v3": [168.8108]}})
    if url.endswith("/v1/history"):
        return FakeResponse({"has_more": False, "history": [
            {"request_id": "req-a", "date_unix": ts, "character_count_change_from": 0, "character_count_change_to": 1154},
            {"request_id": "req-b", "date_unix": ts, "character_count_change_from": 1154, "character_count_change_to": 5023},
            {"request_id": "test-x", "date_unix": ts, "character_count_change_from": 5023, "character_count_change_to": 5795},
            {"request_id": "old", "date_unix": 1000, "character_count_change_from": 0, "character_count_change_to": 281},
        ]})
    day_start = int(datetime(NOW.year, NOW.month, NOW.day, tzinfo=UTC).timestamp())
    if url.endswith("/v1/organization/costs"):
        return FakeResponse({"has_more": False, "data": [{"start_time": day_start, "results": [
            {"line_item": "gpt-5.6-terra, input", "project_id": "proj_A", "amount": {"value": 0.002}},
            {"line_item": "gpt-5.6-terra, output", "project_id": "proj_A", "amount": {"value": 0.024}},
            {"line_item": "gpt-image-2.5-sunburst image, output", "project_id": "proj_A", "amount": {"value": 0.09}},
            {"line_item": "gpt-image-2.5-sunburst text, input", "project_id": "proj_A", "amount": {"value": 0.005}},
            {"line_item": "moderations", "project_id": "proj_A", "amount": {"value": 0.0}},
            {"line_item": "gpt-4o, output", "project_id": "proj_OTHER", "amount": {"value": 9.0}},
        ]}]})
    if url.endswith("/v1/organization/usage/completions"):
        minute = ts - ts % 60
        return FakeResponse({"has_more": False, "data": [
            {"start_time": minute, "results": [
                {"model": "gpt-5.6-terra", "project_id": "proj_A", "num_model_requests": 1,
                 "input_uncached_tokens": 1000, "output_tokens": 2000},  # story 002
                {"model": "gpt-image-2.5-sunburst", "project_id": "proj_A", "num_model_requests": 1,
                 "input_text_tokens": 600, "output_image_tokens": 2000},  # story 002
            ]},
            {"start_time": minute - 7200, "results": [
                {"model": "gpt-image-2.5-sunburst", "project_id": "proj_A", "num_model_requests": 1,
                 "input_text_tokens": 400, "output_image_tokens": 1000},  # a manual test two hours earlier
            ]},
        ]})
    raise AssertionError(url)


@pytest.fixture
def audited(project, monkeypatch):
    monkeypatch.setattr(billing.requests, "get", fake_get)
    monkeypatch.delenv("OPENAI_ADMIN_KEY", raising=False)
    settings = make_settings(project)
    settings = settings.model_copy(update={"secrets": Secrets(elevenlabs_api_key=SecretStr("k" * 20))})
    db = Database(project / "db.sqlite")
    store = ManifestStore(settings)
    for story_id, request_id, credits in (("002", "req-a", 1154), ("003", "req-b", 3869)):
        manifest = Manifest(story_id=story_id, pipeline_version="1", prompt_version="1")
        manifest.cost.add(CostItem(stage="generate_audio", provider="elevenlabs", model="eleven_v3", units=credits,
                                   unit_type="characters", usd=credits * 0.10 / 1000))
        manifest.cost.add(CostItem(stage="generate_images", provider="openai", model="img", units=1, unit_type="images",
                                   usd=0.5))
        store.save(manifest)
        db.upsert_story(story_id, status="PUBLISHED", manifest_path=str(store.paths(story_id).manifest_index))
        db.record_api_usage(story_id=story_id, batch_id=None, stage="generate_audio", provider="elevenlabs",
                            model="eleven_v3", units=credits, unit_type="characters", cost_usd=credits * 0.10 / 1000,
                            request_id=request_id)
    return settings, db, store


def test_elevenlabs_billing_math_is_exact(audited):
    settings, _db, _store = audited
    result = billing.elevenlabs_billing(settings, datetime(NOW.year, NOW.month, 1, tzinfo=UTC), NOW)
    assert result.credits == 5795 and result.usd == pytest.approx(2.109984)
    assert result.usd_per_1k_credits == pytest.approx(0.364104)
    assert result.request_credits == {"req-a": 1154, "req-b": 3869, "test-x": 772}  # old period excluded


def test_audit_rewrites_voice_costs_and_reports_outside_usage(audited):
    settings, db, store = audited
    report = billing.audit(settings, db, apply=True)
    el = report["elevenlabs"]
    assert el["billed_usd"] == pytest.approx(2.109984)
    assert el["credits_outside_pipeline"] == 772 and el["usd_outside_pipeline"] == pytest.approx(0.281088, abs=1e-6)
    assert report["recorded_after"]["elevenlabs"] == pytest.approx(1.828896, abs=1e-5)
    assert report["recorded_after"]["elevenlabs"] + el["usd_outside_pipeline"] == pytest.approx(el["billed_usd"], abs=1e-5)
    manifest = store.load("002")
    voice = next(i for i in manifest.cost.items if i.provider == "elevenlabs")
    assert voice.usd == pytest.approx(1154 * 0.364104 / 1000) and voice.estimated is False
    assert manifest.cost.total_usd == pytest.approx(voice.usd + 0.5)
    assert db.get_story("002")["estimated_cost"] == pytest.approx(round(1154 * 0.364104 / 1000, 4), abs=1e-4)
    assert "OPENAI_ADMIN_KEY" in report["openai"]["error"]


def test_line_item_parsing():
    assert billing.parse_line_item("gpt-5.6-terra, cache writes") == ("gpt-5.6-terra", "cache writes")
    assert billing.parse_line_item("gpt-image-2.5-sunburst image, output") == ("gpt-image-2.5-sunburst", "image, output")
    assert billing.parse_line_item("moderations") == ("moderations", "")


def test_openai_per_story_costs_come_from_usage_and_costs_apis(audited, monkeypatch):
    settings, db, store = audited
    monkeypatch.setenv("OPENAI_ADMIN_KEY", "sk-admin-test")
    for model, cost in (("gpt-5.6-terra", 0.5), ("gpt-image-2.5-sunburst", 2.0)):
        db.record_api_usage(story_id="002", batch_id=None, stage="x", provider="openai", model=model, units=10,
                            unit_type="tokens", cost_usd=cost)
    report = billing.audit(settings, db, apply=True)
    oa = report["openai"]
    assert oa["project_id"] == "proj_A" and oa["billed_usd"] == pytest.approx(0.121)  # other projects excluded
    # real prices: terra 2/12 per 1M, sunburst text 5/1M, image output 30/1M (derived from the fake bill)
    story_002 = 1000 * 2e-6 + 2000 * 12e-6 + 600 * 5e-6 + 2000 * 30e-6
    outside = 400 * 5e-6 + 1000 * 30e-6
    assert oa["per_story_usd"] == {"002": pytest.approx(story_002)}
    assert oa["usd_outside_pipeline"] == pytest.approx(outside)
    assert story_002 + outside == pytest.approx(oa["billed_usd"])
    assert report["recorded_after"]["openai"] == pytest.approx(story_002)
    manifest = store.load("002")
    assert sum(i.usd for i in manifest.cost.items if i.provider == "openai") == pytest.approx(story_002)


def test_openai_apply_recovers_rows_that_were_zeroed(audited, monkeypatch):
    settings, db, store = audited
    monkeypatch.setenv("OPENAI_ADMIN_KEY", "sk-admin-test")
    for model in ("gpt-5.6-terra", "gpt-image-2.5-sunburst"):
        db.record_api_usage(story_id="002", batch_id=None, stage="x", provider="openai", model=model, units=10,
                            unit_type="tokens", cost_usd=0.0)
    manifest = store.load("002")
    for item in manifest.cost.items:
        item.usd = 0.0
    store.save(manifest)
    report = billing.audit(settings, db, apply=True)
    target = report["openai"]["per_story_usd"]["002"]
    assert target > 0
    assert report["recorded_after"]["openai"] == pytest.approx(target)
    assert sum(i.usd for i in store.load("002").cost.items if i.provider == "openai") == pytest.approx(target)
