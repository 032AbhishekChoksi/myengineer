"""Provider-agnostic LLMGateway: routing, retries, fallbacks, usage, and structured output."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.errors import BadRequestError
from app.llm.base import LLMProvider
from app.llm.providers.anthropic_provider import AnthropicProvider
from app.llm.providers.fake_provider import FakeProvider
from app.llm.providers.gemini_provider import GeminiProvider
from app.llm.providers.ollama_provider import OllamaProvider
from app.llm.providers.openai_provider import OpenAIProvider
from app.llm.registry import ModelRegistry
from app.llm.retry import RetryPolicy, execute_with_retry
from app.llm.types import (
    ChatMessage,
    EmbeddingResponse,
    LLMAuthError,
    LLMCapabilityError,
    LLMError,
    LLMRequest,
    LLMRequestMetadata,
    LLMResponse,
    LLMStructuredOutputError,
    LLMTimeoutError,
    ModelInfo,
    StreamChunk,
    TokenUsage,
)
from app.llm.usage import UsageService, calculate_cost_usd, estimate_tokens
from app.services.credential_service import CredentialService

logger = structlog.get_logger("app.llm.gateway")


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


class LLMGateway:
    """Single entry point for all LLM completion and streaming calls."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: ModelRegistry,
        credentials: CredentialService,
        usage_service: UsageService,
        retry_policy: RetryPolicy | None = None,
        provider_overrides: dict[str, LLMProvider] | None = None,
        sleep_fn: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._registry = registry
        self._credentials = credentials
        self._usage = usage_service
        self._retry_policy = retry_policy or RetryPolicy()
        self._provider_overrides = provider_overrides or {}
        self._sleep_fn = sleep_fn

    async def build_provider(self, provider_name: str) -> LLMProvider:
        """Instantiate an LLMProvider adapter using resolved credentials."""
        if provider_name in self._provider_overrides:
            return self._provider_overrides[provider_name]

        info = self._registry.get_provider_info(provider_name)
        if info is None:
            raise BadRequestError(
                f"Unknown LLM provider '{provider_name}'", code="unknown_provider"
            )

        cred = await self._credentials.resolve_credential(provider_name)
        if info.requires_api_key and not cred.api_key:
            raise LLMAuthError(
                f"API key is not configured for provider '{provider_name}'",
                provider=provider_name,
                model="",
            )

        if info.type == "fake":
            return FakeProvider(name=provider_name)
        if info.type == "openai":
            return OpenAIProvider(
                name=provider_name,
                api_key=cred.api_key,
                base_url=cred.base_url,
            )
        if info.type == "anthropic":
            return AnthropicProvider(
                api_key=cred.api_key,
                base_url=cred.base_url,
            )
        if info.type == "gemini":
            return GeminiProvider(api_key=cred.api_key)
        if info.type == "ollama":
            return OllamaProvider(base_url=cred.base_url or self._settings.ollama_base_url)

        raise BadRequestError(
            f"Unsupported provider type '{info.type}'", code="unsupported_provider"
        )

    async def _resolve_candidates(
        self, req: LLMRequest, role: str | None
    ) -> list[tuple[str, str, ModelInfo | None]]:
        if req.model:
            return [self._registry.resolve_model(req.model)]
        if role:
            overrides = await self._credentials.get_model_roles()
            candidate_ids = self._registry.get_role_candidates(role, overrides=overrides)
            return [self._registry.resolve_model(cid) for cid in candidate_ids]
        raise BadRequestError("Either 'model' or 'role' must be specified", code="missing_model")

    def _log_call(
        self,
        *,
        provider: str,
        model: str,
        latency_ms: int,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        retries: int,
        status: str,
        req: LLMRequest | None = None,
        response_text: str | None = None,
    ) -> None:
        fields: dict[str, Any] = {
            "provider": provider,
            "model": model,
            "latency_ms": latency_ms,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
            "retries": retries,
            "status": status,
        }
        if self._settings.log_llm_payloads and req is not None:
            fields["messages"] = [m.model_dump() for m in req.messages]
            if response_text is not None:
                fields["response_text"] = response_text
        logger.info("llm_call", **fields)

    async def _record_usage_safe(
        self,
        *,
        req: LLMRequest,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str,
        estimated: bool = False,
        error_code: str | None = None,
    ) -> None:
        await self._usage.record(
            project_id=req.metadata.project_id,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            status=status,
            estimated=estimated,
            error_code=error_code,
        )

    async def complete(self, req: LLMRequest, *, role: str | None = None) -> LLMResponse:
        """Execute a completion with retries, fallbacks, usage tracking, and structured output."""
        candidates = await self._resolve_candidates(req, role)
        last_error: Exception | None = None

        for provider_name, model_name, catalog_info in candidates:
            started = time.perf_counter()
            retries = 0
            try:
                if req.tools and catalog_info is not None and not catalog_info.supports_tools:
                    raise LLMCapabilityError(
                        f"Model '{provider_name}/{model_name}' does not support tool calling",
                        provider=provider_name,
                        model=model_name,
                    )
                provider = await self.build_provider(provider_name)
                provider_req = req.model_copy(update={"model": model_name})

                if req.response_schema is not None:
                    response, retries = await self._complete_structured(
                        provider=provider,
                        req=provider_req,
                        schema=req.response_schema,
                        catalog_info=catalog_info,
                    )
                else:

                    async def _op(
                        p: LLMProvider = provider,
                        r: LLMRequest = provider_req,
                    ) -> LLMResponse:
                        return await asyncio.wait_for(
                            p.complete(r),
                            timeout=r.timeout_s,
                        )

                    try:
                        response, retries = await execute_with_retry(
                            _op,
                            self._retry_policy,
                            sleep_fn=self._sleep_fn,
                        )
                    except TimeoutError as exc:
                        raise LLMTimeoutError(
                            f"Request timed out after {provider_req.timeout_s}s",
                            provider=provider_name,
                            model=model_name,
                        ) from exc

                cost = calculate_cost_usd(
                    response.usage.input_tokens,
                    response.usage.output_tokens,
                    catalog_info,
                )
                usage = response.usage.model_copy(update={"cost_usd": cost})
                final_resp = response.model_copy(
                    update={"model": f"{provider_name}/{model_name}", "usage": usage}
                )
                latency_ms = int((time.perf_counter() - started) * 1000)

                await self._record_usage_safe(
                    req=req,
                    provider=provider_name,
                    model=model_name,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cost_usd=cost,
                    latency_ms=latency_ms,
                    status="success",
                )
                self._log_call(
                    provider=provider_name,
                    model=model_name,
                    latency_ms=latency_ms,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cost_usd=cost,
                    retries=retries,
                    status="success",
                    req=req,
                    response_text=final_resp.text,
                )
                return final_resp

            except asyncio.CancelledError:
                latency_ms = int((time.perf_counter() - started) * 1000)
                await self._record_usage_safe(
                    req=req,
                    provider=provider_name,
                    model=model_name,
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=0.0,
                    latency_ms=latency_ms,
                    status="cancelled",
                )
                raise
            except LLMError as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                await self._record_usage_safe(
                    req=req,
                    provider=provider_name,
                    model=model_name,
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=0.0,
                    latency_ms=latency_ms,
                    status="error",
                    error_code=exc.code,
                )
                self._log_call(
                    provider=provider_name,
                    model=model_name,
                    latency_ms=latency_ms,
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=0.0,
                    retries=retries,
                    status="error",
                    req=req,
                )
                last_error = exc
                if not role:
                    raise

        assert last_error is not None
        raise last_error

    async def _complete_structured(
        self,
        *,
        provider: LLMProvider,
        req: LLMRequest,
        schema: type[BaseModel],
        catalog_info: ModelInfo | None,
    ) -> tuple[LLMResponse, int]:
        schema_json = json.dumps(schema.model_json_schema())
        working_req = req
        if catalog_info is None or not catalog_info.supports_json_schema:
            hint = ChatMessage(
                role="system",
                content=(f"Respond ONLY with valid JSON matching this JSON Schema:\n{schema_json}"),
            )
            working_req = req.model_copy(update={"messages": [hint, *req.messages]})

        total_retries = 0
        for attempt in range(2):

            async def _op(current_req: LLMRequest = working_req) -> LLMResponse:
                return await asyncio.wait_for(
                    provider.complete(current_req),
                    timeout=current_req.timeout_s,
                )

            response, retries = await execute_with_retry(
                _op,
                self._retry_policy,
                sleep_fn=self._sleep_fn,
            )
            total_retries += retries
            cleaned = _strip_json_fences(response.text)
            try:
                validated = schema.model_validate_json(cleaned)
                return response.model_copy(
                    update={"text": validated.model_dump_json()}
                ), total_retries
            except ValidationError as exc:
                if attempt == 1:
                    raise LLMStructuredOutputError(
                        f"Structured output validation failed for {schema.__name__}: {exc}",
                        provider=provider.name,
                        model=req.model,
                        details=exc.errors(),
                    ) from exc
                correction = ChatMessage(
                    role="user",
                    content=(
                        "Your previous response was not valid JSON for the required schema. "
                        f"Validation error: {exc}. Return ONLY valid JSON."
                    ),
                )
                working_req = working_req.model_copy(
                    update={
                        "messages": [
                            *working_req.messages,
                            ChatMessage(role="assistant", content=response.text),
                            correction,
                        ]
                    }
                )
        raise LLMStructuredOutputError(
            "Structured output failed",
            provider=provider.name,
            model=req.model,
        )

    async def stream(
        self, req: LLMRequest, *, role: str | None = None
    ) -> AsyncIterator[StreamChunk]:
        """Stream completion chunks with cancellation propagation and usage recording."""
        candidates = await self._resolve_candidates(req, role)
        provider_name, model_name, catalog_info = candidates[0]
        if req.tools and catalog_info is not None and not catalog_info.supports_tools:
            raise LLMCapabilityError(
                f"Model '{provider_name}/{model_name}' does not support tool calling",
                provider=provider_name,
                model=model_name,
            )
        provider = await self.build_provider(provider_name)
        provider_req = req.model_copy(update={"model": model_name})

        started = time.perf_counter()
        collected_text: list[str] = []
        observed_usage: TokenUsage | None = None
        status_str = "success"
        error_code: str | None = None
        upstream = provider.stream(provider_req)

        try:
            async for chunk in upstream:
                if chunk.delta:
                    collected_text.append(chunk.delta)
                if chunk.usage is not None:
                    observed_usage = chunk.usage
                if chunk.finish_reason is not None:
                    final_usage = self._finalize_stream_usage(
                        req=provider_req,
                        collected_text="".join(collected_text),
                        observed_usage=observed_usage,
                        catalog_info=catalog_info,
                    )
                    observed_usage = final_usage
                    yield chunk.model_copy(update={"usage": final_usage})
                else:
                    yield chunk
        except asyncio.CancelledError:
            status_str = "cancelled"
            raise
        except LLMError as exc:
            status_str = "error"
            error_code = exc.code
            raise
        finally:
            aclose = getattr(upstream, "aclose", None)
            if callable(aclose):
                await aclose()

            latency_ms = int((time.perf_counter() - started) * 1000)
            final_usage = self._finalize_stream_usage(
                req=provider_req,
                collected_text="".join(collected_text),
                observed_usage=observed_usage,
                catalog_info=catalog_info,
            )
            await self._record_usage_safe(
                req=req,
                provider=provider_name,
                model=model_name,
                input_tokens=final_usage.input_tokens,
                output_tokens=final_usage.output_tokens,
                cost_usd=final_usage.cost_usd or 0.0,
                latency_ms=latency_ms,
                status=status_str,
                estimated=final_usage.estimated,
                error_code=error_code,
            )
            self._log_call(
                provider=provider_name,
                model=model_name,
                latency_ms=latency_ms,
                input_tokens=final_usage.input_tokens,
                output_tokens=final_usage.output_tokens,
                cost_usd=final_usage.cost_usd or 0.0,
                retries=0,
                status=status_str,
                req=req,
                response_text="".join(collected_text),
            )

    def _finalize_stream_usage(
        self,
        *,
        req: LLMRequest,
        collected_text: str,
        observed_usage: TokenUsage | None,
        catalog_info: ModelInfo | None,
    ) -> TokenUsage:
        if observed_usage is not None and (
            observed_usage.input_tokens > 0 or observed_usage.output_tokens > 0
        ):
            cost = calculate_cost_usd(
                observed_usage.input_tokens,
                observed_usage.output_tokens,
                catalog_info,
            )
            return observed_usage.model_copy(update={"cost_usd": cost})

        prompt_text = "\n".join(m.text_content() for m in req.messages)
        in_tok = estimate_tokens(prompt_text, req.model)
        out_tok = estimate_tokens(collected_text, req.model) if collected_text else 0
        cost = calculate_cost_usd(in_tok, out_tok, catalog_info)
        return TokenUsage(
            input_tokens=in_tok,
            output_tokens=out_tok,
            total=in_tok + out_tok,
            cost_usd=cost,
            estimated=True,
        )

    async def embed(
        self,
        texts: list[str],
        *,
        model: str = "fake/fake-embed",
        metadata: LLMRequestMetadata | None = None,
        batch_size: int = 32,
    ) -> EmbeddingResponse:
        """Generate embeddings with batching, dimension validation, and usage tracking."""
        if not texts:
            return EmbeddingResponse(
                embeddings=[],
                model=model,
                provider=model.split("/", 1)[0] if "/" in model else "fake",
                dimensions=0,
                usage=TokenUsage(),
            )
        provider_name, bare_model = model.split("/", 1) if "/" in model else ("fake", model)
        provider = await self.build_provider(provider_name)
        t0 = time.perf_counter()
        all_vecs: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]

            async def _embed_batch(b: list[str] = batch) -> list[list[float]]:
                return await provider.embed(b, model=bare_model)

            vecs, _ = await execute_with_retry(
                _embed_batch,
                policy=self._retry_policy,
                sleep_fn=self._sleep_fn,
            )
            all_vecs.extend(vecs)

        dims = len(all_vecs[0]) if all_vecs else 0
        if any(len(v) != dims for v in all_vecs):
            raise LLMCapabilityError(
                "Inconsistent embedding dimensions returned by provider",
                provider=provider_name,
                model=model,
            )
        in_tok = sum(estimate_tokens(t, model) for t in texts)
        usage = TokenUsage(
            input_tokens=in_tok, output_tokens=0, total=in_tok, cost_usd=0.0, estimated=True
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return EmbeddingResponse(
            embeddings=all_vecs,
            model=model,
            provider=provider_name,
            dimensions=dims,
            usage=usage,
            latency_ms=latency_ms,
        )
