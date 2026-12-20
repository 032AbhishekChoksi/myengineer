"""OpenAI and OpenAI-compatible (Groq, Mistral, OpenRouter, LM Studio, vLLM) provider."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import openai
from openai import AsyncOpenAI

from app.llm.base import LLMProvider
from app.llm.retry import classify_http_status, parse_retry_after
from app.llm.tool_utils import build_tool_call, extract_tool_choice_name
from app.llm.types import (
    ChatMessage,
    LLMAuthError,
    LLMError,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMTimeoutError,
    ModelInfo,
    StreamChunk,
    TokenUsage,
    ToolCall,
    ToolCallDelta,
    ToolCallPart,
    ToolResultMessage,
)


class OpenAIProvider(LLMProvider):
    """Adapter for OpenAI and any OpenAI-compatible chat completions endpoint."""

    def __init__(
        self,
        *,
        name: str = "openai",
        api_key: str | None = None,
        base_url: str | None = None,
        http_client: Any = None,
    ) -> None:
        self.name = name
        self._api_key = api_key or "not-required"
        self._base_url = base_url
        self._http_client = http_client

    def _client(self, timeout_s: float) -> AsyncOpenAI:
        kwargs: dict[str, Any] = {
            "api_key": self._api_key,
            "timeout": timeout_s,
            "max_retries": 0,  # Gateway owns retry policy
        }
        if self._base_url:
            kwargs["base_url"] = self._base_url
        if self._http_client is not None:
            kwargs["http_client"] = self._http_client
        return AsyncOpenAI(**kwargs)

    def _map_error(self, exc: Exception, model: str) -> LLMError:
        if isinstance(exc, openai.AuthenticationError):
            return LLMAuthError(str(exc), provider=self.name, model=model)
        if isinstance(exc, openai.APITimeoutError):
            return LLMTimeoutError(str(exc), provider=self.name, model=model)
        if isinstance(exc, openai.APIStatusError):
            retry_after = parse_retry_after(
                exc.response.headers.get("Retry-After") if exc.response is not None else None
            )
            return classify_http_status(
                exc.status_code,
                str(exc),
                provider=self.name,
                model=model,
                retry_after_s=retry_after,
            )
        return LLMProviderError(str(exc), provider=self.name, model=model, retryable=True)

    def _serialize_messages(self, req: LLMRequest) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for msg in req.messages:
            if isinstance(msg, ToolResultMessage):
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.tool_call_id,
                        "content": msg.content,
                    }
                )
                continue

            assert isinstance(msg, ChatMessage)
            if msg.role == "tool":
                results = msg.tool_results()
                if results:
                    for res in results:
                        out.append(
                            {
                                "role": "tool",
                                "tool_call_id": res.tool_call_id,
                                "content": res.content,
                            }
                        )
                else:
                    out.append({"role": "tool", "content": msg.text_content()})
                continue

            if msg.role == "assistant" and not isinstance(msg.content, str):
                tool_calls = [p for p in msg.content if isinstance(p, ToolCallPart)]
                text = msg.text_content()
                entry: dict[str, Any] = {"role": "assistant", "content": text or None}
                if tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments),
                            },
                        }
                        for tc in tool_calls
                    ]
                out.append(entry)
                continue

            out.append({"role": msg.role, "content": msg.text_content()})
        return out

    def _build_kwargs(self, req: LLMRequest, *, stream: bool) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": self._serialize_messages(req),
            "temperature": req.temperature,
            "stream": stream,
        }
        if req.max_tokens is not None:
            kwargs["max_tokens"] = req.max_tokens
        if req.stop:
            kwargs["stop"] = req.stop
        if stream:
            kwargs["stream_options"] = {"include_usage": True}
        if req.tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters_json_schema,
                    },
                }
                for t in req.tools
            ]
            if req.tool_choice is not None:
                choice_name = extract_tool_choice_name(req.tool_choice)
                if choice_name:
                    kwargs["tool_choice"] = {
                        "type": "function",
                        "function": {"name": choice_name},
                    }
                else:
                    kwargs["tool_choice"] = req.tool_choice
        if req.response_schema is not None and not stream:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": req.response_schema.__name__,
                    "schema": req.response_schema.model_json_schema(),
                    "strict": True,
                },
            }
        return kwargs

    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Execute a non-streaming OpenAI chat completion."""
        started = time.perf_counter()
        client = self._client(req.timeout_s)
        try:
            resp = await client.chat.completions.create(**self._build_kwargs(req, stream=False))
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

        choice = resp.choices[0] if resp.choices else None
        text = (choice.message.content or "") if choice and choice.message else ""
        raw_calls = (
            (getattr(choice.message, "tool_calls", None) or []) if choice and choice.message else []
        )
        tool_calls = [
            build_tool_call(
                call_id=str(getattr(tc, "id", "") or f"call_{idx}"),
                name=str(tc.function.name),
                raw_arguments=tc.function.arguments,
            )
            for idx, tc in enumerate(raw_calls)
            if getattr(tc, "function", None) is not None
        ]
        finish_reason = (choice.finish_reason or "stop") if choice else "stop"
        in_tok = int(resp.usage.prompt_tokens) if resp.usage else 0
        out_tok = int(resp.usage.completion_tokens) if resp.usage else 0
        latency_ms = int((time.perf_counter() - started) * 1000)

        return LLMResponse(
            text=text,
            model=req.model,
            provider=self.name,
            usage=TokenUsage(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total=in_tok + out_tok,
            ),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            latency_ms=latency_ms,
            raw_id=getattr(resp, "id", None),
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Stream OpenAI chat completion deltas including assembled tool calls."""
        client = self._client(req.timeout_s)
        acc: dict[int, dict[str, str]] = {}
        try:
            stream_resp = await client.chat.completions.create(
                **self._build_kwargs(req, stream=True)
            )
            last_finish: str | None = None
            last_usage: TokenUsage | None = None
            emitted_final = False

            async for chunk in stream_resp:
                delta = ""
                finish_reason: str | None = None
                tc_deltas: list[ToolCallDelta] = []

                if chunk.choices:
                    c0 = chunk.choices[0]
                    if c0.delta:
                        if c0.delta.content:
                            delta = c0.delta.content
                        if getattr(c0.delta, "tool_calls", None):
                            for tc_delta in c0.delta.tool_calls:
                                idx = int(getattr(tc_delta, "index", 0) or 0)
                                slot = acc.setdefault(idx, {"id": "", "name": "", "args": ""})
                                tc_id = getattr(tc_delta, "id", None)
                                if tc_id:
                                    slot["id"] = str(tc_id)
                                fn = getattr(tc_delta, "function", None)
                                fn_name = getattr(fn, "name", None) if fn else None
                                fn_args = getattr(fn, "arguments", None) if fn else None
                                if fn_name:
                                    slot["name"] += str(fn_name)
                                if fn_args:
                                    slot["args"] += str(fn_args)
                                tc_deltas.append(
                                    ToolCallDelta(
                                        index=idx,
                                        id=str(tc_id) if tc_id else None,
                                        name=str(fn_name) if fn_name else None,
                                        arguments_delta=str(fn_args or ""),
                                    )
                                )
                    finish_reason = c0.finish_reason
                    if finish_reason is not None:
                        last_finish = finish_reason

                usage: TokenUsage | None = None
                if getattr(chunk, "usage", None) is not None:
                    in_tok = int(chunk.usage.prompt_tokens or 0)
                    out_tok = int(chunk.usage.completion_tokens or 0)
                    usage = TokenUsage(
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total=in_tok + out_tok,
                    )
                    last_usage = usage

                assembled: list[ToolCall] = []
                if finish_reason is not None and acc:
                    assembled = [
                        build_tool_call(
                            call_id=slot["id"] or f"call_{idx}",
                            name=slot["name"],
                            raw_arguments=slot["args"],
                        )
                        for idx, slot in sorted(acc.items())
                    ]
                    emitted_final = True

                if delta or tc_deltas or finish_reason is not None or usage is not None:
                    yield StreamChunk(
                        delta=delta,
                        tool_call_deltas=tc_deltas,
                        tool_calls=assembled,
                        finish_reason=finish_reason,
                        usage=usage,
                    )

            if acc and not emitted_final:
                assembled = [
                    build_tool_call(
                        call_id=slot["id"] or f"call_{idx}",
                        name=slot["name"],
                        raw_arguments=slot["args"],
                    )
                    for idx, slot in sorted(acc.items())
                ]
                yield StreamChunk(
                    delta="",
                    tool_calls=assembled,
                    finish_reason=last_finish or "tool_calls",
                    usage=last_usage,
                )
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

    async def list_models(self) -> list[ModelInfo]:
        """List models from the OpenAI-compatible /models endpoint."""
        client = self._client(10.0)
        try:
            resp = await client.models.list()
        except Exception as exc:
            raise self._map_error(exc, "") from exc

        return [
            ModelInfo(
                id=f"{self.name}/{m.id}",
                provider=self.name,
                model_name=m.id,
                display_name=m.id,
                context_window=128000,
                available=True,
            )
            for m in resp.data
        ]

    async def health_check(self) -> bool:
        """Verify API key and endpoint reachability."""
        client = self._client(5.0)
        try:
            await client.models.list()
            return True
        except Exception:
            return False
