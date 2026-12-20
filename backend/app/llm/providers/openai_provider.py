"""OpenAI and OpenAI-compatible (Groq, Mistral, OpenRouter, LM Studio, vLLM) provider."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

import openai
from openai import AsyncOpenAI

from app.llm.base import LLMProvider
from app.llm.retry import classify_http_status, parse_retry_after
from app.llm.types import (
    LLMAuthError,
    LLMError,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    LLMTimeoutError,
    ModelInfo,
    StreamChunk,
    TokenUsage,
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

    def _build_kwargs(self, req: LLMRequest, *, stream: bool) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": [{"role": m.role, "content": m.text_content()} for m in req.messages],
            "temperature": req.temperature,
            "stream": stream,
        }
        if req.max_tokens is not None:
            kwargs["max_tokens"] = req.max_tokens
        if req.stop:
            kwargs["stop"] = req.stop
        if stream:
            kwargs["stream_options"] = {"include_usage": True}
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
            finish_reason=finish_reason,
            latency_ms=latency_ms,
            raw_id=getattr(resp, "id", None),
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Stream OpenAI chat completion deltas."""
        client = self._client(req.timeout_s)
        try:
            stream_resp = await client.chat.completions.create(
                **self._build_kwargs(req, stream=True)
            )
            async for chunk in stream_resp:
                delta = ""
                finish_reason: str | None = None
                if chunk.choices:
                    c0 = chunk.choices[0]
                    if c0.delta and c0.delta.content:
                        delta = c0.delta.content
                    finish_reason = c0.finish_reason

                usage: TokenUsage | None = None
                if getattr(chunk, "usage", None) is not None:
                    in_tok = int(chunk.usage.prompt_tokens or 0)
                    out_tok = int(chunk.usage.completion_tokens or 0)
                    usage = TokenUsage(
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total=in_tok + out_tok,
                    )

                if delta or finish_reason is not None or usage is not None:
                    yield StreamChunk(
                        delta=delta,
                        finish_reason=finish_reason,
                        usage=usage,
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
