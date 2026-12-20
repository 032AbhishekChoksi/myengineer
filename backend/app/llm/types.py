"""Core provider-agnostic LLM types and normalized exception hierarchy."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.errors import AppError


class TextPart(BaseModel):
    """Plain text content part."""

    type: Literal["text"] = "text"
    text: str


class ImagePart(BaseModel):
    """Image URL or base64 reference part for future multimodal support."""

    type: Literal["image"] = "image"
    url: str
    mime_type: str | None = None


ContentPart = TextPart | ImagePart


class ChatMessage(BaseModel):
    """Provider-agnostic chat message supporting text or structured content parts."""

    role: Literal["system", "user", "assistant"]
    content: str | list[ContentPart]

    def text_content(self) -> str:
        """Return flattened text content for text-only providers or token estimation."""
        if isinstance(self.content, str):
            return self.content
        return "\n".join(part.text for part in self.content if isinstance(part, TextPart))


class LLMRequestMetadata(BaseModel):
    """Tracing and attribution metadata attached to an LLM call."""

    project_id: uuid.UUID | None = None
    purpose: str = "chat"


class LLMRequest(BaseModel):
    """Normalized request passed to an LLMProvider."""

    model: str = ""
    messages: list[ChatMessage]
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
    stop: list[str] | None = None
    response_schema: type[BaseModel] | None = None
    timeout_s: float = Field(default=60.0, gt=0.0)
    metadata: LLMRequestMetadata = Field(default_factory=LLMRequestMetadata)


class TokenUsage(BaseModel):
    """Normalized token usage and optional computed USD cost."""

    input_tokens: int = 0
    output_tokens: int = 0
    total: int = 0
    cost_usd: float | None = None
    estimated: bool = False


class LLMResponse(BaseModel):
    """Normalized non-streaming LLM response."""

    text: str
    model: str
    provider: str
    usage: TokenUsage
    finish_reason: str = "stop"
    latency_ms: int = 0
    raw_id: str | None = None


class StreamChunk(BaseModel):
    """Normalized streaming delta chunk."""

    delta: str
    finish_reason: str | None = None
    usage: TokenUsage | None = None


class ModelInfo(BaseModel):
    """Model catalog entry loaded from models.yaml."""

    id: str
    provider: str
    model_name: str
    display_name: str
    context_window: int
    input_cost_per_1m: float = 0.0
    output_cost_per_1m: float = 0.0
    supports_json_schema: bool = False
    available: bool = False


class ProviderCatalogInfo(BaseModel):
    """Provider metadata from models.yaml."""

    name: str
    display_name: str
    type: str
    base_url: str | None = None
    requires_api_key: bool = True


class LLMError(AppError):
    """Base normalized exception for all LLM provider failures."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        provider: str,
        model: str,
        retryable: bool,
        status_code: int = 502,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(code=code, message=message, status_code=status_code)
        self.provider = provider
        self.model = model
        self.retryable = retryable
        self.retry_after_s = retry_after_s


class LLMAuthError(LLMError):
    """Authentication or authorization failure (non-retryable)."""

    def __init__(self, message: str, *, provider: str, model: str) -> None:
        super().__init__(
            code="llm_auth_error",
            message=message,
            provider=provider,
            model=model,
            retryable=False,
            status_code=401,
        )


class LLMRateLimitError(LLMError):
    """Rate limit exceeded (retryable, may include Retry-After)."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(
            code="llm_rate_limit",
            message=message,
            provider=provider,
            model=model,
            retryable=True,
            status_code=429,
            retry_after_s=retry_after_s,
        )


class LLMTimeoutError(LLMError):
    """Upstream request timed out (retryable)."""

    def __init__(self, message: str, *, provider: str, model: str) -> None:
        super().__init__(
            code="llm_timeout",
            message=message,
            provider=provider,
            model=model,
            retryable=True,
            status_code=504,
        )


class LLMContextLengthError(LLMError):
    """Prompt exceeded model context window (non-retryable)."""

    def __init__(self, message: str, *, provider: str, model: str) -> None:
        super().__init__(
            code="llm_context_length",
            message=message,
            provider=provider,
            model=model,
            retryable=False,
            status_code=400,
        )


class LLMProviderError(LLMError):
    """Generic upstream provider error."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str,
        retryable: bool = True,
        status_code: int = 502,
    ) -> None:
        super().__init__(
            code="llm_provider_error",
            message=message,
            provider=provider,
            model=model,
            retryable=retryable,
            status_code=status_code,
        )


class LLMStructuredOutputError(LLMError):
    """Model output failed Pydantic response_schema validation after retry."""

    def __init__(self, message: str, *, provider: str, model: str, details: Any = None) -> None:
        super().__init__(
            code="llm_structured_output_error",
            message=message,
            provider=provider,
            model=model,
            retryable=False,
            status_code=422,
        )
        self.details = details
