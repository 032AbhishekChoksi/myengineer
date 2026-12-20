"""Unit tests for Phase 2.1 LLM gateway tool-calling support across all providers."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.config import Settings
from app.llm.gateway import LLMGateway
from app.llm.providers.anthropic_provider import AnthropicProvider
from app.llm.providers.fake_provider import FakeProvider, FakeTurn
from app.llm.providers.gemini_provider import GeminiProvider
from app.llm.providers.ollama_provider import OllamaProvider
from app.llm.providers.openai_provider import OpenAIProvider
from app.llm.registry import ModelRegistry
from app.llm.types import (
    ChatMessage,
    LLMCapabilityError,
    LLMRequest,
    ModelInfo,
    ToolCall,
    ToolCallPart,
    ToolResultMessage,
    ToolSpec,
)


def _sample_tool() -> ToolSpec:
    return ToolSpec(
        name="read_file",
        description="Read a file",
        parameters_json_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    )


async def test_fake_provider_scripted_tool_calls_complete_and_stream() -> None:
    provider = FakeProvider(
        responses=[
            FakeTurn(
                text="Let me check.",
                tool_calls=[ToolCall(id="tc1", name="read_file", arguments={"path": "a.py"})],
            ),
            "Done!",
        ]
    )
    req = LLMRequest(
        model="fake-coding",
        messages=[ChatMessage(role="user", content="Read a.py")],
        tools=[_sample_tool()],
    )
    chunks = [c async for c in provider.stream(req)]
    assert "".join(c.delta for c in chunks) == "Let me check."
    assert chunks[-1].tool_calls[0].name == "read_file"
    assert chunks[-1].tool_calls[0].arguments == {"path": "a.py"}
    assert chunks[-1].finish_reason == "tool_calls"

    resp = await provider.complete(req)
    assert resp.text == "Done!"
    assert resp.tool_calls == []


async def test_openai_provider_tool_calls_and_malformed_json() -> None:
    fake_resp = SimpleNamespace(
        id="chatcmpl-tc",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content="",
                    tool_calls=[
                        SimpleNamespace(
                            id="call_1",
                            function=SimpleNamespace(name="read_file", arguments="{bad json"),
                        )
                    ],
                ),
                finish_reason="tool_calls",
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )

    async def fake_stream() -> AsyncIterator[object]:
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(
                                index=0,
                                id="call_2",
                                function=SimpleNamespace(name="read_file", arguments='{"path":'),
                            )
                        ],
                    ),
                    finish_reason=None,
                )
            ],
            usage=None,
        )
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(
                                index=0,
                                id=None,
                                function=SimpleNamespace(name=None, arguments='"b.py"}'),
                            )
                        ],
                    ),
                    finish_reason="tool_calls",
                )
            ],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=6),
        )

    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(side_effect=[fake_resp, fake_stream()])

    provider = OpenAIProvider(api_key="k")
    with patch.object(provider, "_client", return_value=mock_client):
        req = LLMRequest(
            model="gpt-4.1",
            messages=[
                ChatMessage(
                    role="assistant",
                    content=[ToolCallPart(id="prev", name="list_dir", arguments={"path": "."})],
                ),
                ToolResultMessage(tool_call_id="prev", content="a.py"),
            ],
            tools=[_sample_tool()],
            tool_choice={"name": "read_file"},
        )
        resp = await provider.complete(req)
        assert len(resp.tool_calls) == 1
        assert resp.tool_calls[0].parse_error is not None
        assert resp.tool_calls[0].raw_arguments == "{bad json"

        chunks = [c async for c in provider.stream(req)]
        assert chunks[-1].tool_calls[0].name == "read_file"
        assert chunks[-1].tool_calls[0].arguments == {"path": "b.py"}


async def test_anthropic_provider_tool_calls() -> None:
    fake_resp = SimpleNamespace(
        id="msg_1",
        content=[
            SimpleNamespace(type="text", text="Checking..."),
            SimpleNamespace(
                type="tool_use", id="toolu_1", name="read_file", input={"path": "x.py"}
            ),
        ],
        usage=SimpleNamespace(input_tokens=10, output_tokens=8),
        stop_reason="tool_use",
    )
    mock_client = MagicMock()
    mock_client.messages.create = AsyncMock(return_value=fake_resp)

    provider = AnthropicProvider(api_key="k")
    with patch.object(provider, "_client", return_value=mock_client):
        req = LLMRequest(
            model="claude-sonnet-4-20250514",
            messages=[
                ChatMessage(role="user", content="go"),
                ChatMessage(
                    role="assistant",
                    content=[ToolCallPart(id="t0", name="list_dir", arguments={})],
                ),
                ToolResultMessage(tool_call_id="t0", content="x.py"),
            ],
            tools=[_sample_tool()],
            tool_choice="required",
        )
        resp = await provider.complete(req)
        assert resp.text == "Checking..."
        assert resp.tool_calls[0].name == "read_file"
        assert resp.tool_calls[0].arguments == {"path": "x.py"}


async def test_gemini_provider_tool_calls() -> None:
    fake_resp = SimpleNamespace(
        text="",
        function_calls=[SimpleNamespace(id="g1", name="read_file", args={"path": "g.py"})],
        usage_metadata=SimpleNamespace(prompt_token_count=5, candidates_token_count=3),
    )
    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)

    provider = GeminiProvider(api_key="k")
    with patch.object(provider, "_client", return_value=mock_client):
        req = LLMRequest(
            model="gemini-2.5-pro",
            messages=[ChatMessage(role="user", content="hi")],
            tools=[_sample_tool()],
            tool_choice="auto",
        )
        resp = await provider.complete(req)
        assert resp.tool_calls[0].name == "read_file"
        assert resp.tool_calls[0].arguments == {"path": "g.py"}


async def test_ollama_provider_tool_calls_and_capability_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        if body["model"] == "no-tools":
            return httpx.Response(
                400,
                json={"error": "registry.ollama.ai/library/tiny:latest does not support tools"},
            )
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": "read_file", "arguments": {"path": "o.py"}}}
                    ],
                },
                "prompt_eval_count": 4,
                "eval_count": 2,
                "done_reason": "stop",
            },
        )

    provider = OllamaProvider(transport=httpx.MockTransport(handler))
    ok_req = LLMRequest(
        model="qwen2.5-coder:14b",
        messages=[ChatMessage(role="user", content="hi")],
        tools=[_sample_tool()],
    )
    resp = await provider.complete(ok_req)
    assert resp.tool_calls[0].arguments == {"path": "o.py"}

    bad_req = LLMRequest(
        model="no-tools",
        messages=[ChatMessage(role="user", content="hi")],
        tools=[_sample_tool()],
    )
    with pytest.raises(LLMCapabilityError):
        await provider.complete(bad_req)


async def test_gateway_enforces_supports_tools_flag(tmp_path: object) -> None:
    registry = ModelRegistry()
    registry._models["fake/no-tools"] = ModelInfo(
        id="fake/no-tools",
        provider="fake",
        model_name="no-tools",
        display_name="No Tools",
        context_window=8192,
        supports_tools=False,
    )
    creds = MagicMock()
    usage = MagicMock()
    usage.record = AsyncMock()
    gw = LLMGateway(
        settings=Settings(),
        registry=registry,
        credentials=creds,
        usage_service=usage,
        provider_overrides={"fake": FakeProvider()},
    )
    req = LLMRequest(
        model="fake/no-tools",
        messages=[ChatMessage(role="user", content="hi")],
        tools=[_sample_tool()],
    )
    with pytest.raises(LLMCapabilityError):
        await gw.complete(req)
    with pytest.raises(LLMCapabilityError):
        async for _ in gw.stream(req):
            pass
