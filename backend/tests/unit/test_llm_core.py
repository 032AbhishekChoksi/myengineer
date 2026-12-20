"""Unit tests for LLM registry, retry policy, error classification, and cost calculation."""

from __future__ import annotations

import pytest

from app.errors import BadRequestError
from app.llm.registry import ModelRegistry
from app.llm.retry import (
    RetryPolicy,
    classify_http_status,
    compute_backoff_delay,
    execute_with_retry,
    parse_retry_after,
)
from app.llm.types import LLMAuthError, LLMRateLimitError
from app.llm.usage import calculate_cost_usd, estimate_tokens


def test_registry_resolves_models_and_roles() -> None:
    registry = ModelRegistry()
    provider, model_name, info = registry.resolve_model("openai/gpt-4.1")
    assert provider == "openai"
    assert model_name == "gpt-4.1"
    assert info is not None
    assert info.input_cost_per_1m == 2.0

    with pytest.raises(BadRequestError):
        registry.resolve_model("no-slash")

    with pytest.raises(BadRequestError):
        registry.resolve_model("unknown_provider/model-x")

    candidates = registry.get_role_candidates("coding")
    assert candidates[0] == "fake/fake-coding"
    assert "anthropic/claude-sonnet-4-20250514" in candidates

    with pytest.raises(BadRequestError):
        registry.get_role_candidates("nonexistent_role")


def test_retry_error_classification_and_backoff() -> None:
    auth_err = classify_http_status(401, "Invalid key", provider="openai", model="gpt-4.1")
    assert isinstance(auth_err, LLMAuthError)
    assert auth_err.retryable is False

    rl_err = classify_http_status(
        429, "Rate limit", provider="openai", model="gpt-4.1", retry_after_s=2.5
    )
    assert isinstance(rl_err, LLMRateLimitError)
    assert rl_err.retryable is True
    assert rl_err.retry_after_s == 2.5

    ctx_err = classify_http_status(
        400, "maximum context length exceeded", provider="openai", model="gpt-4.1"
    )
    assert ctx_err.retryable is False
    assert ctx_err.code == "llm_context_length"

    srv_err = classify_http_status(503, "Overloaded", provider="openai", model="gpt-4.1")
    assert srv_err.retryable is True

    assert parse_retry_after("3.5") == 3.5
    assert parse_retry_after("invalid") is None

    policy = RetryPolicy(max_attempts=3, base_delay_s=1.0, max_delay_s=10.0, jitter=False)
    assert compute_backoff_delay(1, policy) == 1.0
    assert compute_backoff_delay(2, policy) == 2.0
    assert compute_backoff_delay(1, policy, retry_after_s=4.0) == 4.0


async def test_execute_with_retry_behavior() -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    attempts = 0

    async def flaky_op() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise LLMRateLimitError("slow down", provider="fake", model="m", retry_after_s=0.1)
        return "ok"

    res, retries = await execute_with_retry(
        flaky_op,
        RetryPolicy(max_attempts=3, jitter=False),
        sleep_fn=fake_sleep,
    )
    assert res == "ok"
    assert retries == 2
    assert sleeps == [0.1, 0.1]

    async def auth_fail_op() -> str:
        raise LLMAuthError("bad key", provider="fake", model="m")

    with pytest.raises(LLMAuthError):
        await execute_with_retry(auth_fail_op, RetryPolicy(max_attempts=3), sleep_fn=fake_sleep)


def test_token_estimation_and_cost_calculation() -> None:
    tokens = estimate_tokens("hello world from myengineer", "gpt-4.1")
    assert tokens > 0

    registry = ModelRegistry()
    info = registry.get_model_info("openai/gpt-4.1")
    cost = calculate_cost_usd(500_000, 250_000, info)
    # 0.5 * 2.0 + 0.25 * 8.0 = 1.0 + 2.0 = 3.0
    assert cost == 3.0
    assert calculate_cost_usd(100, 100, None) == 0.0
