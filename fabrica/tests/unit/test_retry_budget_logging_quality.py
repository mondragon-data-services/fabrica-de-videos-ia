import json
import logging
import random

import pytest

from kids_story_factory.database import Database
from kids_story_factory.logging_config import JsonFormatter, RedactingFilter, redact, register_secrets
from kids_story_factory.models import Manifest
from kids_story_factory.pipeline.budget import BudgetExceeded, CostTracker
from kids_story_factory.pipeline.retry import ProviderError, RetryPolicy, TransientError, call_with_retry
from kids_story_factory.providers.mock import MockTextProvider
from kids_story_factory.quality.originality import OriginalityChecker
from kids_story_factory.quality.safety import SafetyTerms
from kids_story_factory.story.planner import plan_story
from tests.conftest import make_settings, story_input

LOG = logging.getLogger("kids_story_factory.test")


@pytest.mark.parametrize("status,retryable", [(429, True), (500, True), (502, True), (503, True), (504, True),
                                              (400, False), (401, False), (403, False), (422, False)])
def test_retry_policy_matches_spec(status, retryable):
    assert ProviderError("x", status_code=status).retryable is retryable


def test_backoff_formula_and_cap():
    policy = RetryPolicy(max_retries=5, base_seconds=2, max_delay_seconds=60)
    rng = random.Random(1)
    delays = [policy.delay(a, rng) for a in range(6)]
    for attempt, delay in enumerate(delays):
        assert min(60, 2 * 2 ** attempt) <= delay <= min(60, 2 * 2 ** attempt + 2)
    assert delays[-1] == 60


def test_call_with_retry_is_bounded():
    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        raise ProviderError("busy", status_code=503)

    with pytest.raises(ProviderError):
        call_with_retry(flaky, RetryPolicy(max_retries=3, base_seconds=0.01), logger=LOG, operation="t",
                        sleep=sleeps.append)
    assert len(calls) == 4 and len(sleeps) == 3


def test_call_with_retry_does_not_retry_401_and_recovers_from_transient():
    calls = []

    def unauthorized():
        calls.append(1)
        raise ProviderError("no", status_code=401)

    with pytest.raises(ProviderError):
        call_with_retry(unauthorized, RetryPolicy(3, 0), logger=LOG, operation="t", sleep=lambda s: None)
    assert len(calls) == 1

    attempts = iter([TransientError("timeout"), "ok"])

    def sometimes():
        value = next(attempts)
        if isinstance(value, Exception):
            raise value
        return value

    assert call_with_retry(sometimes, RetryPolicy(3, 0), logger=LOG, operation="t", sleep=lambda s: None) == "ok"


def test_budget_blocks_story_and_batch(project):
    settings = make_settings(project, overrides={"budget": {"max_story_cost_usd": 1.0, "max_batch_cost_usd": 1.5}})
    db = Database(project / "db.sqlite")
    tracker = CostTracker(settings, db, batch_id="b1")
    m = Manifest(story_id="s1", pipeline_version="1", prompt_version="1")
    tracker.record(m, stage="x", provider="openai", model="m", units=1, unit_type="images", usd=0.9)
    tracker.check(m, 0.05, "next")
    with pytest.raises(BudgetExceeded, match="BUDGET_EXCEEDED"):
        tracker.check(m, 0.2, "next")
    other = Manifest(story_id="s2", pipeline_version="1", prompt_version="1")
    tracker.record(other, stage="x", provider="openai", model="m", units=1, unit_type="images", usd=0.5)
    with pytest.raises(BudgetExceeded) as info:
        tracker.check(other, 0.2, "next")
    assert info.value.scope == "batch"
    tracker.record(other, stage="x", provider="mock", model="m", units=1, unit_type="images", usd=99)
    assert other.cost.total_usd == 0.5  # mock providers are free
    tracker.record(other, stage="x", provider="openai", model="m", units=1, unit_type="images", usd=5, cached=True)
    assert other.cost.total_usd == 0.5  # cache hits are free


def test_secrets_never_reach_logs():
    register_secrets(["super-secret-value-123"])
    assert "super-secret" not in redact("key=super-secret-value-123")
    assert "sk-abc" not in redact("using sk-abcdefghijklmnopqrstuvwxyz0123")
    assert "ya29" not in redact("token ya29.a0AfH6SMBxyz")
    record = logging.LogRecord("kids_story_factory", logging.INFO, __file__, 1,
                               "calling with xi-api-key: sk_1234567890abcdefghij and super-secret-value-123", None, None)
    record.details = {"api_key": "plain", "nested": {"refresh_token": "abc"}}
    RedactingFilter().filter(record)
    output = JsonFormatter().format(record)
    payload = json.loads(output)
    assert "super-secret" not in output and "sk_1234567890" not in output and "plain" not in output
    assert payload["details"]["api_key"] == "***REDACTED***"


def test_safety_terms_detect_blocking_and_review(project):
    terms = SafetyTerms.load(project / "config" / "safety.yaml")
    blocking = terms.scan("O lobo pegou uma FACA e havia sangue", "scene_1")
    assert {f.severity for f in blocking} == {"block"}
    review = terms.scan("Um fantasma muito simpático", "scene_2")
    assert review and all(f.severity == "review" for f in review)
    assert terms.scan("A coelhinha armou uma cabana no armário", "scene_3") == []


def test_originality_detects_renamed_copies(project):
    settings = make_settings(project)
    db = Database(project / "o.sqlite")
    checker = OriginalityChecker(db, max_similarity=0.8)
    story = story_input()
    plan = plan_story(story, settings)
    variables = {"language": "pt-BR", "title_seed": story.title_seed, "theme": story.theme,
                 "protagonist": "Lilo", "supporting_characters": "Tuco", "moral": story.moral,
                 "scene_count": plan.scene_count, "words_per_scene": plan.words_per_scene, "words_per_second": 2}
    from kids_story_factory.models import StoryScript

    original = StoryScript.model_validate(MockTextProvider().generate_json(
        system="", user="", schema={}, schema_name="story_generation", variables=variables).data)
    checker.register("A", original)
    renamed_json = json.loads(json.dumps(original.model_dump()).replace("Lilo", "Nina").replace("Tuco", "Bolt"))
    renamed = StoryScript.model_validate(renamed_json)
    result = checker.check("B", renamed)
    assert result.status == "FAIL" and result.details["closest"][0]["story_id"] == "A"
    assert checker.check("A", original).details["compared"] == 0  # a story never matches itself
