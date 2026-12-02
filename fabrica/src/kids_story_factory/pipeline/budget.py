"""Cost estimation and budget enforcement (section 37). Never continue silently past a limit."""

from __future__ import annotations

import threading

from kids_story_factory.config import Settings
from kids_story_factory.database import Database
from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import CostItem, Manifest

logger = get_logger(__name__)


class BudgetExceeded(RuntimeError):
    def __init__(self, message: str, *, scope: str, limit: float, projected: float) -> None:
        super().__init__(message)
        self.scope = scope
        self.limit = limit
        self.projected = projected


class CostTracker:
    def __init__(self, settings: Settings, db: Database, batch_id: str | None = None) -> None:
        self.settings = settings
        self.db = db
        self.batch_id = batch_id
        self._lock = threading.Lock()

    # -- estimates ------------------------------------------------------------

    def text_cost(self, input_tokens: int, output_tokens: int) -> float:
        p = self.settings.pricing
        return (input_tokens * p.openai_text_input_per_1m_tokens + output_tokens * p.openai_text_output_per_1m_tokens) / 1e6

    def estimate_text(self, prompt_chars: int, expected_output_tokens: int) -> float:
        return self.text_cost(prompt_chars // 4 + 1, expected_output_tokens)

    def image_cost(self, count: int, quality: str) -> float:
        return count * self.settings.pricing.image_price(quality)

    def image_usage_cost(self, text_input_tokens: int | None, image_input_tokens: int | None,
                         output_tokens: int | None) -> float | None:
        """Cost from the token usage reported by the image API; None when no usage was reported."""
        if output_tokens is None and text_input_tokens is None and image_input_tokens is None:
            return None
        p = self.settings.pricing
        return ((text_input_tokens or 0) * p.openai_image_text_input_per_1m_tokens
                + (image_input_tokens or 0) * p.openai_image_image_input_per_1m_tokens
                + (output_tokens or 0) * p.openai_image_output_per_1m_tokens) / 1e6

    def tts_cost(self, characters: int) -> float:
        return characters / 1000.0 * self.settings.pricing.elevenlabs_per_1k_characters

    # -- enforcement ----------------------------------------------------------

    def check(self, manifest: Manifest, estimated_usd: float, stage: str) -> None:
        budget = self.settings.budget
        with self._lock:
            projected_story = manifest.cost.total_usd + estimated_usd
            if projected_story > budget.max_story_cost_usd:
                raise BudgetExceeded(
                    f"BUDGET_EXCEEDED: story {manifest.story_id} stage {stage} would reach "
                    f"${projected_story:.4f} (limit ${budget.max_story_cost_usd:.2f})",
                    scope="story", limit=budget.max_story_cost_usd, projected=projected_story)
            if self.batch_id:
                projected_batch = self.db.batch_cost(self.batch_id) + estimated_usd
                if projected_batch > budget.max_batch_cost_usd:
                    raise BudgetExceeded(
                        f"BUDGET_EXCEEDED: batch {self.batch_id} would reach ${projected_batch:.4f} "
                        f"(limit ${budget.max_batch_cost_usd:.2f})",
                        scope="batch", limit=budget.max_batch_cost_usd, projected=projected_batch)

    def record(self, manifest: Manifest, *, stage: str, provider: str, model: str, units: float, unit_type: str,
               usd: float, request_id: str | None = None, cached: bool = False, estimated: bool = True) -> None:
        # Offline mock providers are free: never let them consume story/batch budget.
        cost = 0.0 if cached or provider == "mock" else round(usd, 6)
        with self._lock:
            manifest.cost.add(CostItem(stage=stage, provider=provider, model=model, units=units, unit_type=unit_type,
                                       usd=cost, estimated=estimated))
        self.db.record_api_usage(story_id=manifest.story_id, batch_id=self.batch_id, stage=stage, provider=provider,
                                 model=model, units=units, unit_type=unit_type, cost_usd=cost, estimated=estimated,
                                 request_id=request_id, cached=cached)
        log_event(logger, f"usage {provider}/{model}: {units:g} {unit_type} ${cost:.4f}", story_id=manifest.story_id,
                  stage=stage, provider=provider, model=model, cost_usd=cost, request_id=request_id)
