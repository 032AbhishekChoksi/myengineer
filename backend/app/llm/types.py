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


class ToolSpec(BaseModel):
    """Provider-agnostic tool definition passed in LLMRequest.tools."""

    name: str
    description: str
    parameters_json_schema: dict[str, Any] = Field(default_factory=dict)


class ToolCall(BaseModel):
    """A single tool invocation requested by the model."""

    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    raw_arguments: str | None = None
    parse_error: str | None = None


class ToolCallDelta(BaseModel):
    """Incremental streaming delta for a tool call."""

    index: int = 0
    id: str | None = None
    name: str | None = None
    arguments_delta: str = ""


class ToolCallPart(BaseModel):
    """Assistant message content part representing a tool call."""

    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResultPart(BaseModel):
    """Tool result content part returned to the model."""

    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    content: str
    is_error: bool = False


class ToolResultMessage(BaseModel):
    """Convenience message type representing a tool execution result."""

    role: Literal["tool"] = "tool"
    tool_call_id: str
    content: str
    is_error: bool = False

    def text_content(self) -> str:
        """Return the tool result content for token estimation."""
        return self.content


ContentPart = TextPart | ImagePart | ToolCallPart | ToolResultPart


class ChatMessage(BaseModel):
    """Provider-agnostic chat message supporting text, tool calls, and tool results."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[ContentPart]

    def text_content(self) -> str:
        """Return flattened text content for text-only providers or token estimation."""
        if isinstance(self.content, str):
            return self.content
        parts: list[str] = []
        for part in self.content:
            if isinstance(part, TextPart):
                parts.append(part.text)
            elif isinstance(part, ToolResultPart):
                parts.append(part.content)
        return "\n".join(parts)

    def tool_calls(self) -> list[ToolCall]:
        """Extract any ToolCallParts from this message."""
        if isinstance(self.content, str):
            return []
        return [
            ToolCall(id=p.id, name=p.name, arguments=p.arguments)
            for p in self.content
            if isinstance(p, ToolCallPart)
        ]

    def tool_results(self) -> list[ToolResultPart]:
        """Extract any ToolResultParts from this message."""
        if isinstance(self.content, str):
            return []
        return [p for p in self.content if isinstance(p, ToolResultPart)]


class ToolChoiceName(BaseModel):
    """Explicit tool-choice target by tool name."""

    name: str


ToolChoice = Literal["auto", "none", "required"] | ToolChoiceName | dict[str, str]


class LLMRequestMetadata(BaseModel):
    """Tracing and attribution metadata attached to an LLM call."""

    project_id: uuid.UUID | None = None
    purpose: str = "chat"
    kind: Literal["completion", "embedding"] = "completion"


class LLMRequest(BaseModel):
    """Normalized request passed to an LLMProvider."""

    model: str = ""
    messages: list[ChatMessage | ToolResultMessage]
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
    stop: list[str] | None = None
    response_schema: type[BaseModel] | None = None
    tools: list[ToolSpec] | None = None
    tool_choice: ToolChoice | None = None
    timeout_s: float = Field(default=60.0, gt=0.0)
    metadata: LLMRequestMetadata = Field(default_factory=LLMRequestMetadata)


class TokenUsage(BaseModel):
    """Normalized token usage and optional computed USD cost."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    total: int = 0
    cost_usd: float | None = None
    estimated: bool = False


class EmbeddingResponse(BaseModel):
    """Normalized embedding response."""

    embeddings: list[list[float]]
    model: str
    provider: str
    dimensions: int
    usage: TokenUsage
    latency_ms: int = 0


class LLMResponse(BaseModel):
    """Normalized non-streaming LLM response."""

    text: str
    model: str
    provider: str
    usage: TokenUsage
    tool_calls: list[ToolCall] = Field(default_factory=list)
    finish_reason: str = "stop"
    latency_ms: int = 0
    raw_id: str | None = None


class StreamChunk(BaseModel):
    """Normalized streaming delta chunk."""

    delta: str = ""
    tool_call_deltas: list[ToolCallDelta] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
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
    supports_tools: bool = True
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


class LLMCapabilityError(LLMError):
    """Model or provider does not support a requested capability (e.g. tool calling)."""

    def __init__(self, message: str, *, provider: str, model: str) -> None:
        super().__init__(
            code="llm_capability_error",
            message=message,
            provider=provider,
            model=model,
            retryable=False,
            status_code=400,
        )
