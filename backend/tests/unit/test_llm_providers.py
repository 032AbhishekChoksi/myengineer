"""Unit tests for LLM provider adapters using mocked HTTP/SDK clients."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.llm.providers.anthropic_provider import AnthropicProvider
from app.llm.providers.gemini_provider import GeminiProvider
from app.llm.providers.ollama_provider import OllamaProvider
from app.llm.providers.openai_provider import OpenAIProvider
from app.llm.types import ChatMessage, LLMAuthError, LLMRateLimitError, LLMRequest


async def test_ollama_provider_complete_stream_and_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:14b"}]})
        if request.url.path == "/api/chat":
            body = json.loads(request.content.decode("utf-8"))
            if body.get("stream"):
                ndjson = "\n".join(
                    [
                        json.dumps({"message": {"content": "Hello "}, "done": False}),
                        json.dumps(
                            {
                                "message": {"content": "world"},
                                "done": True,
                                "done_reason": "stop",
                                "prompt_eval_count": 5,
                                "eval_count": 2,
                            }
                        ),
                    ]
                )
                return httpx.Response(200, content=ndjson.encode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "message": {"content": "Ollama reply"},
                    "done_reason": "stop",
                    "prompt_eval_count": 10,
                    "eval_count": 4,
                },
            )
        return httpx.Response(404)

    provider = OllamaProvider(transport=httpx.MockTransport(handler))
    assert await provider.health_check() is True
    models = await provider.list_models()
    assert len(models) == 1
    assert models[0].id == "ollama/qwen2.5-coder:14b"

    req = LLMRequest(
        model="qwen2.5-coder:14b",
        messages=[ChatMessage(role="user", content="Hi")],
    )
    resp = await provider.complete(req)
    assert resp.text == "Ollama reply"
    assert resp.usage.input_tokens == 10
    assert resp.usage.output_tokens == 4

    chunks = [c async for c in provider.stream(req)]
    assert "".join(c.delta for c in chunks) == "Hello world"
    assert chunks[-1].usage is not None
    assert chunks[-1].usage.total == 7

    # Error mapping
    err_provider = OllamaProvider(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(429, text="rate limited", headers={"Retry-After": "2"})
        )
    )
    with pytest.raises(LLMRateLimitError) as exc_info:
        await err_provider.complete(req)
    assert exc_info.value.retry_after_s == 2.0


async def test_openai_provider_complete_and_stream() -> None:
    fake_resp = SimpleNamespace(
        id="chatcmpl-1",
        choices=[
            SimpleNamespace(message=SimpleNamespace(content="OpenAI hi"), finish_reason="stop")
        ],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3),
    )

    async def fake_stream_iter() -> AsyncIterator[object]:
        yield SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="Part1 "), finish_reason=None)],
            usage=None,
        )
        yield SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="Part2"), finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=2),
        )

    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(side_effect=[fake_resp, fake_stream_iter()])
    mock_client.models.list = AsyncMock(
        return_value=SimpleNamespace(data=[SimpleNamespace(id="gpt-4.1")])
    )

    provider = OpenAIProvider(
        name="groq", api_key="test-key", base_url="https://api.groq.com/openai/v1"
    )
    with patch.object(provider, "_client", return_value=mock_client):
        req = LLMRequest(
            model="llama-3.3-70b-versatile", messages=[ChatMessage(role="user", content="Hi")]
        )
        resp = await provider.complete(req)
        assert resp.text == "OpenAI hi"
        assert resp.provider == "groq"
        assert resp.usage.total == 15

        chunks = [c async for c in provider.stream(req)]
        assert "".join(c.delta for c in chunks) == "Part1 Part2"
        assert chunks[-1].usage is not None
        assert chunks[-1].usage.output_tokens == 2
        assert await provider.health_check() is True


async def test_anthropic_provider_maps_system_message() -> None:
    fake_resp = SimpleNamespace(
        id="msg-1",
        content=[SimpleNamespace(type="text", text="Claude reply")],
        usage=SimpleNamespace(input_tokens=8, output_tokens=3),
        stop_reason="end_turn",
    )

    mock_client = MagicMock()
    mock_client.messages.create = AsyncMock(return_value=fake_resp)

    provider = AnthropicProvider(api_key="test-key")
    with patch.object(provider, "_client", return_value=mock_client):
        req = LLMRequest(
            model="claude-sonnet-4-20250514",
            messages=[
                ChatMessage(role="system", content="Be concise."),
                ChatMessage(role="user", content="Hello"),
            ],
        )
        resp = await provider.complete(req)
        assert resp.text == "Claude reply"
        call_kwargs = mock_client.messages.create.call_args.kwargs
        assert call_kwargs["system"] == "Be concise."
        assert call_kwargs["messages"] == [{"role": "user", "content": "Hello"}]


async def test_gemini_provider_complete_and_stream() -> None:
    fake_resp = SimpleNamespace(
        text="Gemini reply",
        usage_metadata=SimpleNamespace(prompt_token_count=9, candidates_token_count=4),
    )

    async def fake_stream_gen() -> AsyncIterator[object]:
        yield SimpleNamespace(text="Gem ", usage_metadata=None)
        yield SimpleNamespace(
            text="stream",
            usage_metadata=SimpleNamespace(prompt_token_count=9, candidates_token_count=2),
        )

    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)
    mock_client.aio.models.generate_content_stream = AsyncMock(return_value=fake_stream_gen())

    provider = GeminiProvider(api_key="test-key")
    with patch.object(provider, "_client", return_value=mock_client):
        req = LLMRequest(
            model="gemini-2.5-flash",
            messages=[
                ChatMessage(role="system", content="System prompt"),
                ChatMessage(role="user", content="Hi"),
            ],
        )
        resp = await provider.complete(req)
        assert resp.text == "Gemini reply"
        assert resp.usage.total == 13

        chunks = [c async for c in provider.stream(req)]
        assert "".join(c.delta for c in chunks) == "Gem stream"
        assert chunks[-1].usage is not None
        assert chunks[-1].usage.total == 11


@pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="OPENAI_API_KEY not set")
async def test_live_openai_integration() -> None:
    provider = OpenAIProvider(api_key=os.environ["OPENAI_API_KEY"])
    assert await provider.health_check() is True


@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY not set")
async def test_live_anthropic_integration() -> None:
    provider = AnthropicProvider(api_key=os.environ["ANTHROPIC_API_KEY"])
    assert await provider.health_check() is True


@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="GEMINI_API_KEY not set")
async def test_live_gemini_integration() -> None:
    provider = GeminiProvider(api_key=os.environ["GEMINI_API_KEY"])
    assert await provider.health_check() is True


@pytest.mark.skipif(not os.environ.get("OLLAMA_LIVE_TEST"), reason="OLLAMA_LIVE_TEST not set")
async def test_live_ollama_integration() -> None:
    provider = OllamaProvider()
    assert isinstance(await provider.health_check(), bool)


def test_openai_auth_error_mapping() -> None:
    import openai

    provider = OpenAIProvider(api_key="bad")
    err = openai.AuthenticationError(
        message="Invalid API key",
        response=MagicMock(status_code=401, headers={}),
        body=None,
    )
    mapped = provider._map_error(err, "gpt-4.1")
    assert isinstance(mapped, LLMAuthError)
    assert mapped.retryable is False


async def test_anthropic_stream_list_and_health() -> None:
    class _FakeAnthropicStream:
        def __init__(self) -> None:
            self.text_stream = self._iter_text()

        async def _iter_text(self) -> AsyncIterator[str]:
            yield "Hello "
            yield "Claude"

        async def get_final_message(self) -> object:
            return SimpleNamespace(
                usage=SimpleNamespace(input_tokens=4, output_tokens=2),
                stop_reason="end_turn",
            )

        async def __aenter__(self) -> _FakeAnthropicStream:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    mock_client = MagicMock()
    mock_client.messages.stream = MagicMock(return_value=_FakeAnthropicStream())
    mock_client.models.list = AsyncMock(
        return_value=SimpleNamespace(
            data=[SimpleNamespace(id="claude-sonnet-4-20250514", display_name="Claude Sonnet 4")]
        )
    )

    provider = AnthropicProvider(api_key="test-key")
    with patch.object(provider, "_client", return_value=mock_client):
        req = LLMRequest(
            model="claude-sonnet-4-20250514",
            messages=[ChatMessage(role="user", content="Hi")],
        )
        chunks = [c async for c in provider.stream(req)]
        assert "".join(c.delta for c in chunks) == "Hello Claude"
        assert chunks[-1].usage is not None
        assert chunks[-1].usage.total == 6
        models = await provider.list_models()
        assert models[0].id == "anthropic/claude-sonnet-4-20250514"
        assert await provider.health_check() is True


async def test_gemini_list_and_health() -> None:
    async def _pager() -> AsyncIterator[object]:
        yield SimpleNamespace(name="models/gemini-2.5-flash", display_name="Gemini 2.5 Flash")

    mock_client = MagicMock()
    mock_client.aio.models.list = AsyncMock(side_effect=[_pager(), _pager()])

    provider = GeminiProvider(api_key="test-key")
    with patch.object(provider, "_client", return_value=mock_client):
        models = await provider.list_models()
        assert models[0].id == "gemini/gemini-2.5-flash"
        assert await provider.health_check() is True


async def test_openai_list_models() -> None:
    mock_client = MagicMock()
    mock_client.models.list = AsyncMock(
        return_value=SimpleNamespace(data=[SimpleNamespace(id="gpt-4.1")])
    )
    provider = OpenAIProvider(api_key="test-key")
    with patch.object(provider, "_client", return_value=mock_client):
        models = await provider.list_models()
        assert models[0].id == "openai/gpt-4.1"
