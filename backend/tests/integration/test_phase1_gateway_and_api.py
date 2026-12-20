"""Integration tests for Phase 1 LLMGateway, credentials, SSE streaming, and usage."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.config import Settings
from app.db.models import LLMUsage
from app.llm.gateway import LLMGateway
from app.llm.providers.fake_provider import FakeProvider
from app.llm.registry import ModelRegistry
from app.llm.retry import RetryPolicy
from app.llm.types import (
    ChatMessage,
    LLMAuthError,
    LLMRateLimitError,
    LLMRequest,
    LLMStructuredOutputError,
)
from app.llm.usage import UsageService
from app.services.credential_service import CredentialService


class CodePlan(BaseModel):
    title: str
    steps: list[str]


async def _make_gateway(
    app: Any,
    settings: Settings,
    provider_overrides: dict[str, Any] | None = None,
) -> tuple[LLMGateway, AsyncSession]:
    session: AsyncSession = app.state.session_factory()
    registry: ModelRegistry = app.state.model_registry
    creds = CredentialService(session=session, settings=settings, registry=registry)
    usage = UsageService(session=session)

    async def no_sleep(_s: float) -> None:
        return None

    gw = LLMGateway(
        settings=settings,
        registry=registry,
        credentials=creds,
        usage_service=usage,
        retry_policy=RetryPolicy(max_attempts=3, jitter=False),
        provider_overrides=provider_overrides or {},
        sleep_fn=no_sleep,
    )
    return gw, session


async def test_gateway_retry_fallback_and_usage_recording(
    app: Any, test_settings: Settings
) -> None:
    flaky_fake = FakeProvider(
        name="fake",
        failures=[LLMRateLimitError("429", provider="fake", model="fake-coding")],
        responses=["Recovered after 429"],
    )
    gw, session = await _make_gateway(app, test_settings, {"fake": flaky_fake})
    try:
        resp = await gw.complete(
            LLMRequest(
                model="fake/fake-coding",
                messages=[ChatMessage(role="user", content="hello")],
            )
        )
        assert resp.text == "Recovered after 429"

        # Now test auth error does NOT retry, and role fallback engages
        auth_fail_fake = FakeProvider(
            name="fake",
            failures=[LLMAuthError("bad key", provider="fake", model="fake-coding")],
        )
        fallback_openai = FakeProvider(name="openai", responses=["Fallback OpenAI reply"])
        gw2, session2 = await _make_gateway(
            app,
            test_settings,
            {"fake": auth_fail_fake, "openai": fallback_openai},
        )
        try:
            resp2 = await gw2.complete(
                LLMRequest(messages=[ChatMessage(role="user", content="hello")]),
                role="reasoning",  # models.yaml: fake/fake-reasoning -> openai/gpt-4.1
            )
            assert resp2.text == "Fallback OpenAI reply"
            assert resp2.provider == "openai"
            assert len(auth_fail_fake.calls) == 1  # did not retry auth error
        finally:
            await session2.close()

        rows = (await session.execute(select(LLMUsage))).scalars().all()
        statuses = [r.status for r in rows]
        assert "success" in statuses
        assert "error" in statuses
    finally:
        await session.close()


async def test_gateway_stream_cancellation_and_estimation(
    app: Any, test_settings: Settings
) -> None:
    slow_fake = FakeProvider(
        name="fake",
        responses=["This is a long streaming response that will be cancelled mid-flight"],
        chunk_delay_s=0.05,
        chunk_size=5,
        emit_usage_on_stream=False,
    )
    gw, session = await _make_gateway(app, test_settings, {"fake": slow_fake})
    try:
        req = LLMRequest(
            model="fake/fake-coding",
            messages=[ChatMessage(role="user", content="stream please")],
        )

        # 1. Cancel mid-stream
        stream_iter = gw.stream(req)
        first = await anext(stream_iter)
        assert first.delta == "This "
        with pytest.raises(asyncio.CancelledError):
            await stream_iter.athrow(asyncio.CancelledError())  # type: ignore[attr-defined]
        assert slow_fake.stream_aborted is True

        # 2. Full stream with no provider usage -> tiktoken estimation
        chunks = [c async for c in gw.stream(req)]
        assert chunks[-1].usage is not None
        assert chunks[-1].usage.estimated is True
        assert chunks[-1].usage.input_tokens > 0

        rows = (await session.execute(select(LLMUsage))).scalars().all()
        assert any(r.status == "cancelled" for r in rows)
        assert any(r.status == "success" and r.estimated is True for r in rows)
    finally:
        await session.close()


async def test_gateway_structured_output_retry_and_failure(
    app: Any, test_settings: Settings
) -> None:
    # 1st response invalid JSON, 2nd valid JSON
    fake_retry = FakeProvider(
        name="fake",
        responses=[
            "not valid json",
            '```json\n{"title": "Plan A", "steps": ["step 1"]}\n```',
        ],
    )
    gw, session = await _make_gateway(app, test_settings, {"fake": fake_retry})
    try:
        req = LLMRequest(
            model="fake/fake-coding",
            messages=[ChatMessage(role="user", content="Make a plan")],
            response_schema=CodePlan,
        )
        resp = await gw.complete(req)
        parsed = CodePlan.model_validate_json(resp.text)
        assert parsed.title == "Plan A"
        assert len(fake_retry.calls) == 2

        # Two invalid responses -> LLMStructuredOutputError
        fake_bad = FakeProvider(name="fake", responses=["bad 1", "bad 2"])
        gw2, session2 = await _make_gateway(app, test_settings, {"fake": fake_bad})
        try:
            with pytest.raises(LLMStructuredOutputError):
                await gw2.complete(req)
        finally:
            await session2.close()
    finally:
        await session.close()


async def test_credentials_api_never_leaks_secrets_in_responses_or_logs(
    client: AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "sk-super-secret-value-9876"
    with caplog.at_level(logging.INFO):
        put_res = await client.put(
            "/api/settings/providers/openai",
            json={"api_key": secret_key, "base_url": "https://api.openai.com/v1"},
        )
    assert put_res.status_code == 200
    body = put_res.json()
    assert body["configured"] is True
    assert body["masked_key"] == "****9876"
    assert secret_key not in json.dumps(body)
    assert secret_key not in caplog.text

    get_res = await client.get("/api/settings/providers/openai")
    assert get_res.status_code == 200
    assert secret_key not in json.dumps(get_res.json())

    models_res = await client.get("/api/llm/models")
    assert models_res.status_code == 200
    openai_models = [m for m in models_res.json() if m["provider"] == "openai"]
    assert all(m["available"] is True for m in openai_models)

    del_res = await client.delete("/api/settings/providers/openai")
    assert del_res.status_code == 204


async def test_sse_chat_endpoint_and_usage_api(app: Any, client: AsyncClient) -> None:
    app.state.provider_overrides["fake"] = FakeProvider(
        name="fake",
        responses=["Hello from FakeProvider!"],
        chunk_size=6,
    )

    proj = (await client.post("/api/projects", json={"name": "LLMChatProj"})).json()
    pid = proj["id"]

    async with client.stream(
        "POST",
        f"/api/projects/{pid}/chat",
        json={"content": "Say hello", "model": "fake/fake-coding"},
    ) as resp:
        assert resp.status_code == 200
        raw_sse = (await resp.aread()).decode("utf-8")

    assert "event: delta" in raw_sse
    assert "event: usage" in raw_sse
    assert "event: done" in raw_sse

    # Verify both user and assistant messages persisted
    msgs = (await client.get(f"/api/projects/{pid}/messages")).json()["items"]
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[0]["content"] == "Say hello"
    assert msgs[1]["role"] == "assistant"
    assert msgs[1]["content"] == "Hello from FakeProvider!"
    assert msgs[1]["is_partial"] is False

    # Verify usage summary endpoint
    usage_res = await client.get(f"/api/llm/usage?project_id={pid}")
    assert usage_res.status_code == 200
    usage_data = usage_res.json()
    assert usage_data["total_calls"] >= 1
    assert usage_data["total_input_tokens"] > 0

    # Verify model-roles GET/PUT
    roles_res = await client.get("/api/settings/model-roles")
    assert roles_res.status_code == 200
    roles_payload = roles_res.json()
    assert "coding" in roles_payload["roles"]

    put_roles = await client.put("/api/settings/model-roles", json=roles_payload)
    assert put_roles.status_code == 200

    test_res = await client.post("/api/settings/providers/fake/test")
    assert test_res.status_code == 200
    assert test_res.json()["ok"] is True


async def test_gateway_build_providers_and_timeout(app: Any, test_settings: Settings) -> None:
    from app.llm.providers.anthropic_provider import AnthropicProvider
    from app.llm.providers.gemini_provider import GeminiProvider
    from app.llm.providers.ollama_provider import OllamaProvider
    from app.llm.providers.openai_provider import OpenAIProvider
    from app.llm.types import LLMTimeoutError

    gw, session = await _make_gateway(app, test_settings)
    try:
        # Missing API key raises LLMAuthError
        with pytest.raises(LLMAuthError):
            await gw.build_provider("openai")

        await gw._credentials.set_provider_credential("openai", api_key="k1", base_url=None)
        await gw._credentials.set_provider_credential("anthropic", api_key="k2", base_url=None)
        await gw._credentials.set_provider_credential("gemini", api_key="k3", base_url=None)

        assert isinstance(await gw.build_provider("openai"), OpenAIProvider)
        assert isinstance(await gw.build_provider("anthropic"), AnthropicProvider)
        assert isinstance(await gw.build_provider("gemini"), GeminiProvider)
        assert isinstance(await gw.build_provider("ollama"), OllamaProvider)
    finally:
        await session.close()

    slow_fake = FakeProvider(name="fake", latency_s=0.2, responses=["late"])
    gw_timeout, session2 = await _make_gateway(app, test_settings, {"fake": slow_fake})
    try:
        with pytest.raises(LLMTimeoutError):
            await gw_timeout.complete(
                LLMRequest(
                    model="fake/fake-coding",
                    messages=[ChatMessage(role="user", content="hi")],
                    timeout_s=0.01,
                )
            )
    finally:
        await session2.close()
