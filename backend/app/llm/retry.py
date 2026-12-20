"""Retry policy, exponential backoff with jitter, and HTTP error normalization."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from app.llm.types import (
    LLMAuthError,
    LLMContextLengthError,
    LLMError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
)

T = TypeVar("T")

_CONTEXT_LENGTH_HINTS = ("context_length", "maximum context", "too many tokens", "token limit")


@dataclass(frozen=True)
class RetryPolicy:
    """Configuration for exponential backoff retries on retryable LLM errors."""

    max_attempts: int = 3
    base_delay_s: float = 0.5
    max_delay_s: float = 16.0
    jitter: bool = True


def parse_retry_after(header_value: str | None) -> float | None:
    """Parse a numeric Retry-After header value in seconds if present."""
    if not header_value:
        return None
    try:
        parsed = float(header_value.strip())
        return max(0.0, parsed)
    except ValueError:
        return None


def compute_backoff_delay(
    attempt: int,
    policy: RetryPolicy,
    retry_after_s: float | None = None,
) -> float:
    """Compute delay before the next retry attempt, honoring Retry-After."""
    if retry_after_s is not None and retry_after_s > 0:
        return min(retry_after_s, policy.max_delay_s)

    exp_delay = min(policy.base_delay_s * (2 ** max(0, attempt - 1)), policy.max_delay_s)
    if not policy.jitter:
        return float(exp_delay)
    return float(exp_delay * (0.5 + random.random() * 0.5))  # noqa: S311


def classify_http_status(
    status_code: int,
    message: str,
    *,
    provider: str,
    model: str,
    retry_after_s: float | None = None,
) -> LLMError:
    """Map an HTTP status code and error message to a normalized LLMError."""
    if status_code in (401, 403):
        return LLMAuthError(message, provider=provider, model=model)
    if status_code == 429:
        return LLMRateLimitError(
            message, provider=provider, model=model, retry_after_s=retry_after_s
        )
    if status_code in (408, 504):
        return LLMTimeoutError(message, provider=provider, model=model)

    lowered = message.lower()
    if status_code in (400, 413, 422) and any(hint in lowered for hint in _CONTEXT_LENGTH_HINTS):
        return LLMContextLengthError(message, provider=provider, model=model)

    if 400 <= status_code < 500:
        return LLMProviderError(
            message,
            provider=provider,
            model=model,
            retryable=False,
            status_code=status_code,
        )

    return LLMProviderError(
        message,
        provider=provider,
        model=model,
        retryable=True,
        status_code=502 if status_code >= 500 else status_code,
    )


async def execute_with_retry(
    operation: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> tuple[T, int]:
    """Execute an async operation with retries on retryable LLMError instances.

    Returns (result, retry_count).
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            result = await operation()
            return result, attempt - 1
        except asyncio.CancelledError:
            raise
        except LLMError as exc:
            if not exc.retryable or attempt >= policy.max_attempts:
                raise
            delay = compute_backoff_delay(attempt, policy, exc.retry_after_s)
            await sleep_fn(delay)
