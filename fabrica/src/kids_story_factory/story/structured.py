"""Structured JSON generation shared by script, character bible and safety review.

render prompt -> cache lookup -> budget check -> provider call with retry -> JSON schema validation -> cost record
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from kids_story_factory.logging_config import get_logger, log_event
from kids_story_factory.models import Manifest, TextResult
from kids_story_factory.pipeline.context import ProductionContext
from kids_story_factory.pipeline.retry import ProviderError, call_with_retry
from kids_story_factory.utils import sha256_parts

logger = get_logger(__name__)


class SchemaValidationError(RuntimeError):
    def __init__(self, prompt_name: str, errors: list[str]) -> None:
        super().__init__(f"{prompt_name}: output failed schema validation: {'; '.join(errors[:5])}")
        self.errors = errors


@dataclass
class StructuredOutput:
    data: dict[str, Any]
    result: TextResult
    prompt_version: str
    input_hash: str
    cached: bool


class StructuredTextService:
    EXPECTED_OUTPUT_TOKENS = {"story_generation": 6000, "story_length_adjustment": 6000, "character_bible": 2000,
                              "safety_review": 800}

    def __init__(self, ctx: ProductionContext) -> None:
        self.ctx = ctx

    def run(self, prompt_name: str, variables: dict[str, Any], *, manifest: Manifest, stage: str,
            feedback: str | None = None, use_cache: bool = True,
            images: list[bytes] | None = None) -> StructuredOutput:
        spec = self.ctx.prompts.get(prompt_name)
        if spec.output_schema is None:
            raise ProviderError(f"prompt {prompt_name} has no output_schema", provider="internal", retryable=False)
        system, user = self.ctx.prompts.render(prompt_name, variables)
        if feedback:
            user = f"{user}\n\nIMPORTANT — your previous answer was rejected for these reasons, fix them:\n{feedback}"
        provider = self.ctx.providers.text
        input_hash = sha256_parts(prompt_name, spec.version, provider.name, provider.model, system, user,
                                  spec.output_schema, [hashlib.sha256(i).hexdigest() for i in images or []])

        cached = self.ctx.cache.get_json("text", input_hash) if use_cache else None
        if cached is not None and not self.ctx.prompts.validate_output(prompt_name, cached.get("data")):
            result = TextResult.model_validate({**cached["result"], "data": cached["data"], "cached": True})
            self.ctx.costs.record(manifest, stage=stage, provider=result.provider, model=result.model, units=0,
                                  unit_type="tokens", usd=0.0, request_id=result.request_id, cached=True)
            log_event(logger, f"{prompt_name}: reused cached generation", story_id=manifest.story_id, stage=stage,
                      input_hash=input_hash, prompt_version=spec.version)
            return StructuredOutput(cached["data"], result, spec.version, input_hash, cached=True)

        expected_tokens = self.EXPECTED_OUTPUT_TOKENS.get(prompt_name, 2000)
        self.ctx.costs.check(manifest, self.ctx.costs.estimate_text(len(system) + len(user), expected_tokens), stage)

        result = call_with_retry(
            lambda: provider.generate_json(system=system, user=user, schema=spec.output_schema,
                                           schema_name=prompt_name, variables=variables, images=images),
            self.ctx.retry_policy, logger=logger, operation=f"{prompt_name} generation",
            story_id=manifest.story_id, stage=stage,
        )
        self.ctx.costs.record(manifest, stage=stage, provider=result.provider, model=result.model,
                              units=result.input_tokens + result.output_tokens, unit_type="tokens",
                              usd=self.ctx.costs.text_cost(result.input_tokens, result.output_tokens),
                              request_id=result.request_id, estimated=not (result.input_tokens or result.output_tokens))

        errors = self.ctx.prompts.validate_output(prompt_name, result.data)
        if errors:
            raise SchemaValidationError(prompt_name, errors)
        self.ctx.cache.put_json("text", input_hash, {
            "prompt": prompt_name, "prompt_version": spec.version, "data": result.data,
            "result": result.model_dump(mode="json", exclude={"data"}),
        })
        log_event(logger, f"{prompt_name}: generated", story_id=manifest.story_id, stage=stage, model=result.model,
                  provider=result.provider, request_id=result.request_id, prompt_version=spec.version,
                  input_hash=input_hash)
        return StructuredOutput(result.data, result, spec.version, input_hash, cached=False)


def to_json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)
