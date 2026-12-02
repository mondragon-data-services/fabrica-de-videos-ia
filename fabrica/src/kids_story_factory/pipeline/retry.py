"""Retry policy (section 38): only recoverable errors, exponential backoff + jitter, bounded attempts."""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from kids_story_factory.logging_config import log_event

T = TypeVar("T")

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404, 409, 413, 422})


class ProviderError(RuntimeError):
    """Error raised by any external provider. `retryable` drives the retry loop."""

    def __init__(self, message: str, *, provider: str = "", status_code: int | None = None,
                 retryable: bool | None = None, request_id: str | None = None,
                 retry_after: float | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.request_id = request_id
        self.retry_after = retry_after
        self.retryable = is_retryable_status(status_code) if retryable is None else retryable
        self.reason = ""  # provider-specific machine reason, e.g. YouTube "quotaExceeded"

    @property
    def is_quota_error(self) -> bool:
        return self.reason in {"quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded", "rateLimitExceeded"}

    def __str__(self) -> str:
        base = super().__str__()
        extras = []
        if self.provider:
            extras.append(f"provider={self.provider}")
        if self.status_code is not None:
            extras.append(f"http={self.status_code}")
        if self.request_id:
            extras.append(f"request_id={self.request_id}")
        return f"{base} ({', '.join(extras)})" if extras else base


class TransientError(ProviderError):
    """Network timeouts / connection resets: always retryable."""

    def __init__(self, message: str, **kwargs: object) -> None:
        kwargs["retryable"] = True
        super().__init__(message, **kwargs)  # type: ignore[arg-type]


def is_retryable_status(status_code: int | None) -> bool:
    return status_code in RETRYABLE_STATUS_CODES


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 3
    base_seconds: float = 2.0
    max_delay_seconds: float = 60.0

    def delay(self, attempt: int, rng: random.Random | None = None) -> float:
        """delay = base * 2^attempt + jitter, capped. `attempt` starts at 0."""
        generator = rng or random
        exponential = self.base_seconds * (2 ** attempt)
        jitter = generator.uniform(0, self.base_seconds)
        return min(self.max_delay_seconds, exponential + jitter)


def call_with_retry(
    fn: Callable[[], T],
    policy: RetryPolicy,
    *,
    logger: logging.Logger,
    operation: str,
    sleep: Callable[[float], None] = time.sleep,
    **log_fields: object,
) -> T:
    attempt = 0
    while True:
        try:
            return fn()
        except ProviderError as exc:
            if not exc.retryable or attempt >= policy.max_retries:
                log_event(logger, f"{operation} failed permanently: {exc}", logging.ERROR, attempt=attempt + 1,
                          http_status=exc.status_code, request_id=exc.request_id, **log_fields)
                raise
            wait = policy.delay(attempt)
            if exc.retry_after:
                wait = min(policy.max_delay_seconds, max(wait, exc.retry_after))
            log_event(logger, f"{operation} retryable error, retrying in {wait:.1f}s: {exc}", logging.WARNING,
                      attempt=attempt + 1, http_status=exc.status_code, request_id=exc.request_id, **log_fields)
            sleep(wait)
            attempt += 1
