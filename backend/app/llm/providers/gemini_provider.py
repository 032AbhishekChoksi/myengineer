"""Google Gemini provider adapter using the official google-genai SDK."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.llm.base import LLMProvider
from app.llm.retry import classify_http_status
from app.llm.types import (
    LLMError,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    ModelInfo,
    StreamChunk,
    TokenUsage,
)


class GeminiProvider(LLMProvider):
    """Adapter for Google Gemini via google-genai."""

    def __init__(self, *, api_key: str | None = None) -> None:
        self.name = "gemini"
        self._api_key = api_key or ""

    def _client(self) -> genai.Client:
        return genai.Client(api_key=self._api_key)

    def _map_error(self, exc: Exception, model: str) -> LLMError:
        if isinstance(exc, genai_errors.APIError):
            status_code = int(getattr(exc, "code", 502) or 502)
            return classify_http_status(
                status_code,
                str(exc),
                provider=self.name,
                model=model,
            )
        return LLMProviderError(str(exc), provider=self.name, model=model, retryable=True)

    def _build_contents_and_config(
        self, req: LLMRequest
    ) -> tuple[list[genai_types.Content], genai_types.GenerateContentConfig]:
        system_parts: list[str] = []
        contents: list[genai_types.Content] = []
        for msg in req.messages:
            if msg.role == "system":
                system_parts.append(msg.text_content())
            else:
                role = "model" if msg.role == "assistant" else "user"
                contents.append(
                    genai_types.Content(
                        role=role,
                        parts=[genai_types.Part.from_text(text=msg.text_content())],
                    )
                )

        config_kwargs: dict[str, Any] = {
            "temperature": req.temperature,
        }
        if system_parts:
            config_kwargs["system_instruction"] = "\n\n".join(system_parts)
        if req.max_tokens is not None:
            config_kwargs["max_output_tokens"] = req.max_tokens
        if req.stop:
            config_kwargs["stop_sequences"] = req.stop
        if req.response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = req.response_schema

        return contents, genai_types.GenerateContentConfig(**config_kwargs)

    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Execute a non-streaming Gemini generate_content call."""
        started = time.perf_counter()
        client = self._client()
        contents, config = self._build_contents_and_config(req)
        try:
            resp = await client.aio.models.generate_content(
                model=req.model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

        meta = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
        latency_ms = int((time.perf_counter() - started) * 1000)

        return LLMResponse(
            text=resp.text or "",
            model=req.model,
            provider=self.name,
            usage=TokenUsage(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total=in_tok + out_tok,
            ),
            finish_reason="stop",
            latency_ms=latency_ms,
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Stream Gemini generate_content_stream deltas."""
        client = self._client()
        contents, config = self._build_contents_and_config(req)
        try:
            stream_resp = await client.aio.models.generate_content_stream(
                model=req.model,
                contents=contents,
                config=config,
            )
            last_usage: TokenUsage | None = None
            async for chunk in stream_resp:
                delta = chunk.text or ""
                meta = getattr(chunk, "usage_metadata", None)
                if meta is not None:
                    in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
                    out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
                    if in_tok or out_tok:
                        last_usage = TokenUsage(
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            total=in_tok + out_tok,
                        )
                if delta:
                    yield StreamChunk(delta=delta)

            yield StreamChunk(delta="", finish_reason="stop", usage=last_usage)
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

    async def list_models(self) -> list[ModelInfo]:
        """List available Gemini models."""
        client = self._client()
        try:
            pager = await client.aio.models.list()
            items: list[ModelInfo] = []
            async for m in pager:
                name = str(getattr(m, "name", "")).removeprefix("models/")
                if not name:
                    continue
                items.append(
                    ModelInfo(
                        id=f"gemini/{name}",
                        provider="gemini",
                        model_name=name,
                        display_name=str(getattr(m, "display_name", name) or name),
                        context_window=1000000,
                        available=True,
                    )
                )
            return items
        except Exception as exc:
            raise self._map_error(exc, "") from exc

    async def health_check(self) -> bool:
        """Verify Gemini API key by listing models."""
        try:
            models = await self.list_models()
            return len(models) > 0
        except Exception:
            return False
