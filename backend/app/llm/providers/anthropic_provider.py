"""Anthropic Messages API provider adapter."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

import anthropic
from anthropic import AsyncAnthropic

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


class AnthropicProvider(LLMProvider):
    """Adapter for Anthropic's official AsyncAnthropic SDK."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        http_client: Any = None,
    ) -> None:
        self.name = "anthropic"
        self._api_key = api_key or ""
        self._base_url = base_url
        self._http_client = http_client

    def _client(self, timeout_s: float) -> AsyncAnthropic:
        kwargs: dict[str, Any] = {
            "api_key": self._api_key,
            "timeout": timeout_s,
            "max_retries": 0,
        }
        if self._base_url:
            kwargs["base_url"] = self._base_url
        if self._http_client is not None:
            kwargs["http_client"] = self._http_client
        return AsyncAnthropic(**kwargs)

    def _map_error(self, exc: Exception, model: str) -> LLMError:
        if isinstance(exc, anthropic.AuthenticationError):
            return LLMAuthError(str(exc), provider=self.name, model=model)
        if isinstance(exc, anthropic.APITimeoutError):
            return LLMTimeoutError(str(exc), provider=self.name, model=model)
        if isinstance(exc, anthropic.APIStatusError):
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

    def _split_messages(self, req: LLMRequest) -> tuple[str | None, list[dict[str, Any]]]:
        system_parts: list[str] = []
        messages: list[dict[str, Any]] = []
        for msg in req.messages:
            if isinstance(msg, ToolResultMessage):
                block = {
                    "type": "tool_result",
                    "tool_use_id": msg.tool_call_id,
                    "content": msg.content,
                    "is_error": msg.is_error,
                }
                if (
                    messages
                    and messages[-1]["role"] == "user"
                    and isinstance(messages[-1]["content"], list)
                ):
                    messages[-1]["content"].append(block)
                else:
                    messages.append({"role": "user", "content": [block]})
                continue

            assert isinstance(msg, ChatMessage)
            if msg.role == "system":
                system_parts.append(msg.text_content())
                continue

            if msg.role == "tool":
                results = msg.tool_results()
                blocks = [
                    {
                        "type": "tool_result",
                        "tool_use_id": r.tool_call_id,
                        "content": r.content,
                        "is_error": r.is_error,
                    }
                    for r in results
                ]
                if blocks:
                    if (
                        messages
                        and messages[-1]["role"] == "user"
                        and isinstance(messages[-1]["content"], list)
                    ):
                        messages[-1]["content"].extend(blocks)
                    else:
                        messages.append({"role": "user", "content": blocks})
                continue

            if msg.role == "assistant" and not isinstance(msg.content, str):
                content_blocks: list[dict[str, Any]] = []
                text = msg.text_content()
                if text:
                    content_blocks.append({"type": "text", "text": text})
                for p in msg.content:
                    if isinstance(p, ToolCallPart):
                        content_blocks.append(
                            {
                                "type": "tool_use",
                                "id": p.id,
                                "name": p.name,
                                "input": p.arguments,
                            }
                        )
                messages.append({"role": "assistant", "content": content_blocks or ""})
                continue

            messages.append({"role": msg.role, "content": msg.text_content()})
        system_prompt = "\n\n".join(p for p in system_parts if p) or None
        return system_prompt, messages

    def _build_kwargs(self, req: LLMRequest) -> dict[str, Any]:
        system_prompt, messages = self._split_messages(req)
        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": messages,
            "max_tokens": req.max_tokens or 4096,
            "temperature": req.temperature,
        }
        if system_prompt is not None:
            kwargs["system"] = system_prompt
        if req.stop:
            kwargs["stop_sequences"] = req.stop
        if req.tools:
            kwargs["tools"] = [
                {
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.parameters_json_schema,
                }
                for t in req.tools
            ]
            if req.tool_choice is not None:
                choice_name = extract_tool_choice_name(req.tool_choice)
                if choice_name:
                    kwargs["tool_choice"] = {"type": "tool", "name": choice_name}
                elif req.tool_choice == "required":
                    kwargs["tool_choice"] = {"type": "any"}
                elif req.tool_choice == "none":
                    kwargs["tool_choice"] = {"type": "none"}
                else:
                    kwargs["tool_choice"] = {"type": "auto"}
        return kwargs

    @staticmethod
    def _extract_tool_calls(content: list[Any]) -> list[ToolCall]:
        calls: list[ToolCall] = []
        for idx, block in enumerate(content):
            if getattr(block, "type", None) == "tool_use":
                raw_input = getattr(block, "input", {})
                calls.append(
                    build_tool_call(
                        call_id=str(getattr(block, "id", "") or f"toolu_{idx}"),
                        name=str(getattr(block, "name", "")),
                        raw_arguments=raw_input if isinstance(raw_input, dict) else str(raw_input),
                    )
                )
        return calls

    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Execute a non-streaming Anthropic messages.create call."""
        started = time.perf_counter()
        client = self._client(req.timeout_s)
        try:
            resp = await client.messages.create(**self._build_kwargs(req))
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

        text_parts = [
            block.text for block in resp.content if getattr(block, "type", None) == "text"
        ]
        tool_calls = self._extract_tool_calls(list(resp.content))
        in_tok = int(resp.usage.input_tokens) if resp.usage else 0
        out_tok = int(resp.usage.output_tokens) if resp.usage else 0
        latency_ms = int((time.perf_counter() - started) * 1000)

        return LLMResponse(
            text="".join(text_parts),
            model=req.model,
            provider=self.name,
            usage=TokenUsage(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total=in_tok + out_tok,
            ),
            tool_calls=tool_calls,
            finish_reason=str(resp.stop_reason or "stop"),
            latency_ms=latency_ms,
            raw_id=getattr(resp, "id", None),
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Stream Anthropic message deltas including tool use blocks."""
        client = self._client(req.timeout_s)
        try:
            async with client.messages.stream(**self._build_kwargs(req)) as stream:
                tool_indices: dict[int, int] = {}
                next_tc_idx = 0
                if hasattr(stream, "__aiter__"):
                    async for event in stream:
                        ev_type = getattr(event, "type", None)
                        if ev_type == "content_block_start":
                            block = getattr(event, "content_block", None)
                            idx = int(getattr(event, "index", 0) or 0)
                            if getattr(block, "type", None) == "tool_use":
                                tc_idx = next_tc_idx
                                next_tc_idx += 1
                                tool_indices[idx] = tc_idx
                                yield StreamChunk(
                                    delta="",
                                    tool_call_deltas=[
                                        ToolCallDelta(
                                            index=tc_idx,
                                            id=str(getattr(block, "id", "")),
                                            name=str(getattr(block, "name", "")),
                                            arguments_delta="",
                                        )
                                    ],
                                )
                        elif ev_type == "content_block_delta":
                            delta_obj = getattr(event, "delta", None)
                            delta_type = getattr(delta_obj, "type", None)
                            if delta_type == "text_delta":
                                text = str(getattr(delta_obj, "text", ""))
                                if text:
                                    yield StreamChunk(delta=text)
                            elif delta_type == "input_json_delta":
                                idx = int(getattr(event, "index", 0) or 0)
                                tc_idx = tool_indices.get(idx, idx)
                                partial_json = str(getattr(delta_obj, "partial_json", ""))
                                if partial_json:
                                    yield StreamChunk(
                                        delta="",
                                        tool_call_deltas=[
                                            ToolCallDelta(
                                                index=tc_idx,
                                                arguments_delta=partial_json,
                                            )
                                        ],
                                    )
                else:
                    async for text in stream.text_stream:
                        yield StreamChunk(delta=text)

                final_msg = await stream.get_final_message()
                final_content = list(getattr(final_msg, "content", None) or [])
                tool_calls = self._extract_tool_calls(final_content)
                in_tok = int(final_msg.usage.input_tokens) if final_msg.usage else 0
                out_tok = int(final_msg.usage.output_tokens) if final_msg.usage else 0
                yield StreamChunk(
                    delta="",
                    tool_calls=tool_calls,
                    finish_reason=str(final_msg.stop_reason or "stop"),
                    usage=TokenUsage(
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total=in_tok + out_tok,
                    ),
                )
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

    async def list_models(self) -> list[ModelInfo]:
        """List models via Anthropic's models.list endpoint."""
        client = self._client(10.0)
        try:
            resp = await client.models.list()
        except Exception as exc:
            raise self._map_error(exc, "") from exc

        return [
            ModelInfo(
                id=f"anthropic/{m.id}",
                provider="anthropic",
                model_name=m.id,
                display_name=getattr(m, "display_name", m.id),
                context_window=200000,
                available=True,
            )
            for m in resp.data
        ]

    async def health_check(self) -> bool:
        """Verify Anthropic API key via models.list."""
        client = self._client(5.0)
        try:
            await client.models.list()
            return True
        except Exception:
            return False
