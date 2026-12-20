"""Deterministic FakeProvider for unit/integration tests and local dev."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Sequence

from app.llm.base import LLMProvider
from app.llm.types import (
    LLMError,
    LLMRequest,
    LLMResponse,
    ModelInfo,
    StreamChunk,
    TokenUsage,
)


class FakeProvider(LLMProvider):
    """Deterministic scripted provider with configurable latency and failure injection."""

    def __init__(
        self,
        *,
        name: str = "fake",
        responses: Sequence[str] | None = None,
        failures: Sequence[LLMError] | None = None,
        latency_s: float = 0.0,
        chunk_delay_s: float = 0.0,
        chunk_size: int = 8,
        models: list[ModelInfo] | None = None,
        healthy: bool = True,
        emit_usage_on_stream: bool = True,
    ) -> None:
        self.name = name
        self._responses = list(responses) if responses is not None else []
        self._failures = list(failures) if failures is not None else []
        self._latency_s = latency_s
        self._chunk_delay_s = chunk_delay_s
        self._chunk_size = max(1, chunk_size)
        self._models = models or []
        self._healthy = healthy
        self._emit_usage_on_stream = emit_usage_on_stream
        self.calls: list[LLMRequest] = []
        self.stream_aborted: bool = False
        self._call_idx = 0

    def _next_reply(self, req: LLMRequest) -> str:
        if self._failures:
            err = self._failures.pop(0)
            raise err
        if self._responses:
            idx = min(self._call_idx, len(self._responses) - 1)
            self._call_idx += 1
            return self._responses[idx]

        last_user = next(
            (m.text_content() for m in reversed(req.messages) if m.role == "user"),
            "",
        )
        if req.response_schema is not None:
            return json.dumps({"echo": last_user, "ok": True})
        return f"[fake:{req.model}] {last_user}".strip()

    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Return a deterministic completion or raise an injected failure."""
        self.calls.append(req)
        started = time.perf_counter()
        if self._latency_s > 0:
            await asyncio.sleep(self._latency_s)
        text = self._next_reply(req)
        latency_ms = int((time.perf_counter() - started) * 1000)
        input_tokens = sum(max(1, len(m.text_content().split())) for m in req.messages)
        output_tokens = max(1, len(text.split()))
        return LLMResponse(
            text=text,
            model=req.model or "fake-coding",
            provider=self.name,
            usage=TokenUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total=input_tokens + output_tokens,
            ),
            finish_reason="stop",
            latency_ms=latency_ms,
            raw_id=f"fake-{len(self.calls)}",
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Yield deterministic chunks, supporting cancellation detection."""
        self.calls.append(req)
        self.stream_aborted = False
        if self._latency_s > 0:
            await asyncio.sleep(self._latency_s)
        text = self._next_reply(req)
        input_tokens = sum(max(1, len(m.text_content().split())) for m in req.messages)
        output_tokens = max(1, len(text.split()))

        try:
            for idx in range(0, len(text), self._chunk_size):
                if self._chunk_delay_s > 0:
                    await asyncio.sleep(self._chunk_delay_s)
                piece = text[idx : idx + self._chunk_size]
                is_last = idx + self._chunk_size >= len(text)
                usage = (
                    TokenUsage(
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        total=input_tokens + output_tokens,
                    )
                    if (is_last and self._emit_usage_on_stream)
                    else None
                )
                yield StreamChunk(
                    delta=piece,
                    finish_reason="stop" if is_last else None,
                    usage=usage,
                )
        except (asyncio.CancelledError, GeneratorExit):
            self.stream_aborted = True
            raise

    async def list_models(self) -> list[ModelInfo]:
        """Return configured fake models."""
        return list(self._models)

    async def health_check(self) -> bool:
        """Return configured health status."""
        return self._healthy
