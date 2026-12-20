"""Ollama REST API provider using httpx and NDJSON streaming."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.llm.base import LLMProvider
from app.llm.retry import classify_http_status, parse_retry_after
from app.llm.types import (
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMTimeoutError,
    ModelInfo,
    StreamChunk,
    TokenUsage,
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

    def _build_payload(self, req: LLMRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": [{"role": m.role, "content": m.text_content()} for m in req.messages],
            "stream": stream,
            "options": {"temperature": req.temperature},
        }
        if req.max_tokens is not None:
            payload["options"]["num_predict"] = req.max_tokens
        if req.stop:
            payload["options"]["stop"] = req.stop
        if req.response_schema is not None:
            payload["format"] = req.response_schema.model_json_schema()
        return payload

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
            raise classify_http_status(
                resp.status_code,
                resp.text,
                provider=self.name,
                model=req.model,
                retry_after_s=parse_retry_after(resp.headers.get("Retry-After")),
            )

        data = resp.json()
        text = str((data.get("message") or {}).get("content", ""))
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
            finish_reason=str(data.get("done_reason") or "stop"),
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
                        raise classify_http_status(
                            resp.status_code,
                            body.decode("utf-8", errors="replace"),
                            provider=self.name,
                            model=req.model,
                            retry_after_s=parse_retry_after(resp.headers.get("Retry-After")),
                        )

                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        chunk_data = json.loads(line)
                        delta = str((chunk_data.get("message") or {}).get("content", ""))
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
                        yield StreamChunk(
                            delta=delta,
                            finish_reason=str(chunk_data.get("done_reason") or "stop")
                            if done
                            else None,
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
