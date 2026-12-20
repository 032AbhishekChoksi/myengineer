"""Ollama REST API provider using httpx and NDJSON streaming."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.llm.base import LLMProvider
from app.llm.retry import classify_http_status, parse_retry_after
from app.llm.tool_utils import build_tool_call
from app.llm.types import (
    ChatMessage,
    LLMCapabilityError,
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


class OllamaProvider(LLMProvider):
    """Adapter for local/remote Ollama instances via /api/chat and /api/tags."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = "ollama"
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    def _client(self, timeout_s: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(timeout_s),
            transport=self._transport,
        )

    def _serialize_messages(self, req: LLMRequest) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for msg in req.messages:
            if isinstance(msg, ToolResultMessage):
                out.append({"role": "tool", "content": msg.content})
                continue
            assert isinstance(msg, ChatMessage)
            if msg.role == "tool":
                out.append({"role": "tool", "content": msg.text_content()})
                continue
            if msg.role == "assistant" and not isinstance(msg.content, str):
                tc_parts = [p for p in msg.content if isinstance(p, ToolCallPart)]
                entry: dict[str, Any] = {"role": "assistant", "content": msg.text_content()}
                if tc_parts:
                    entry["tool_calls"] = [
                        {
                            "function": {
                                "name": p.name,
                                "arguments": p.arguments,
                            }
                        }
                        for p in tc_parts
                    ]
                out.append(entry)
                continue
            out.append({"role": msg.role, "content": msg.text_content()})
        return out

    def _build_payload(self, req: LLMRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": self._serialize_messages(req),
            "stream": stream,
            "options": {"temperature": req.temperature},
        }
        if req.max_tokens is not None:
            payload["options"]["num_predict"] = req.max_tokens
        if req.stop:
            payload["options"]["stop"] = req.stop
        if req.response_schema is not None:
            payload["format"] = req.response_schema.model_json_schema()
        if req.tools:
            payload["tools"] = [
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
        return payload

    @staticmethod
    def _extract_tool_calls(msg_obj: dict[str, Any], start_idx: int = 0) -> list[ToolCall]:
        raw_calls = msg_obj.get("tool_calls") or []
        calls: list[ToolCall] = []
        for idx, tc in enumerate(raw_calls):
            fn = tc.get("function") or {}
            name = str(fn.get("name", ""))
            raw_args = fn.get("arguments")
            call_id = str(tc.get("id") or f"ollama_call_{start_idx + idx}")
            calls.append(
                build_tool_call(
                    call_id=call_id,
                    name=name,
                    raw_arguments=raw_args,
                )
            )
        return calls

    def _handle_error_status(
        self, status_code: int, body: str, model: str, retry_after: str | None
    ) -> None:
        if status_code == 400 and "does not support tools" in body.lower():
            raise LLMCapabilityError(
                f"Ollama model '{model}' does not support tool calling: {body}",
                provider=self.name,
                model=model,
            )
        raise classify_http_status(
            status_code,
            body,
            provider=self.name,
            model=model,
            retry_after_s=parse_retry_after(retry_after),
        )

    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Execute a non-streaming /api/chat call."""
        started = time.perf_counter()
        payload = self._build_payload(req, stream=False)
        try:
            async with self._client(req.timeout_s) as client:
                resp = await client.post("/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(str(exc), provider=self.name, model=req.model) from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError(str(exc), provider=self.name, model=req.model) from exc

        if resp.status_code >= 400:
            self._handle_error_status(
                resp.status_code,
                resp.text,
                req.model,
                resp.headers.get("Retry-After"),
            )

        data = resp.json()
        msg_obj = data.get("message") or {}
        text = str(msg_obj.get("content", ""))
        tool_calls = self._extract_tool_calls(msg_obj)
        in_tok = int(data.get("prompt_eval_count") or 0)
        out_tok = int(data.get("eval_count") or 0)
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
            finish_reason="tool_calls" if tool_calls else str(data.get("done_reason") or "stop"),
            latency_ms=latency_ms,
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Stream NDJSON chunks from Ollama /api/chat."""
        payload = self._build_payload(req, stream=True)
        try:
            async with self._client(req.timeout_s) as client:
                async with client.stream("POST", "/api/chat", json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        self._handle_error_status(
                            resp.status_code,
                            body.decode("utf-8", errors="replace"),
                            req.model,
                            resp.headers.get("Retry-After"),
                        )

                    collected_calls: list[ToolCall] = []
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        chunk_data = json.loads(line)
                        msg_obj = chunk_data.get("message") or {}
                        delta = str(msg_obj.get("content", ""))
                        chunk_calls = self._extract_tool_calls(
                            msg_obj, start_idx=len(collected_calls)
                        )
                        tc_deltas: list[ToolCallDelta] = []
                        for tc in chunk_calls:
                            idx = len(collected_calls)
                            collected_calls.append(tc)
                            tc_deltas.append(
                                ToolCallDelta(
                                    index=idx,
                                    id=tc.id,
                                    name=tc.name,
                                    arguments_delta=json.dumps(tc.arguments),
                                )
                            )
                        done = bool(chunk_data.get("done", False))
                        usage: TokenUsage | None = None
                        if done:
                            in_tok = int(chunk_data.get("prompt_eval_count") or 0)
                            out_tok = int(chunk_data.get("eval_count") or 0)
                            if in_tok or out_tok:
                                usage = TokenUsage(
                                    input_tokens=in_tok,
                                    output_tokens=out_tok,
                                    total=in_tok + out_tok,
                                )
                        done_reason = str(chunk_data.get("done_reason") or "stop")
                        yield StreamChunk(
                            delta=delta,
                            tool_call_deltas=tc_deltas,
                            tool_calls=list(collected_calls) if done else [],
                            finish_reason=(
                                "tool_calls"
                                if (done and collected_calls)
                                else (done_reason if done else None)
                            ),
                            usage=usage,
                        )
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(str(exc), provider=self.name, model=req.model) from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError(str(exc), provider=self.name, model=req.model) from exc

    async def list_models(self) -> list[ModelInfo]:
        """Fetch locally pulled models from /api/tags."""
        try:
            async with self._client(5.0) as client:
                resp = await client.get("/api/tags")
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMProviderError(str(exc), provider=self.name, model="") from exc

        data = resp.json()
        models: list[ModelInfo] = []
        for item in data.get("models") or []:
            model_name = str(item.get("name", ""))
            if not model_name:
                continue
            models.append(
                ModelInfo(
                    id=f"ollama/{model_name}",
                    provider="ollama",
                    model_name=model_name,
                    display_name=model_name,
                    context_window=32768,
                    supports_json_schema=True,
                    supports_tools=True,
                    available=True,
                )
            )
        return models

    async def health_check(self) -> bool:
        """Return True if Ollama /api/tags responds 200."""
        try:
            async with self._client(5.0) as client:
                resp = await client.get("/api/tags")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False
