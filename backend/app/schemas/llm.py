"""Pydantic schemas for LLM gateway, settings, chat streaming, and usage endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ProviderConfigUpdate(BaseModel):
    """Payload to set or update a provider's API key and optional base URL."""

    api_key: str | None = Field(default=None, max_length=512)
    base_url: str | None = Field(default=None, max_length=512)


class ProviderStatusResponse(BaseModel):
    """Write-safe provider configuration status (never returns raw keys)."""

    provider: str
    display_name: str
    requires_api_key: bool
    configured: bool
    source: str
    masked_key: str | None
    base_url: str | None


class ProviderTestResponse(BaseModel):
    """Result of testing a provider's connectivity and credentials."""

    provider: str
    ok: bool
    error: str | None = None


class ModelRoleConfig(BaseModel):
    """Default and fallback models for a single role."""

    default: str | None = None
    fallbacks: list[str] = Field(default_factory=list)


class ModelRolesPayload(BaseModel):
    """Mapping of role name (reasoning, coding, fast) to model configuration."""

    roles: dict[str, ModelRoleConfig]


class ChatStreamRequest(BaseModel):
    """Payload for POST /api/projects/{id}/chat."""

    content: str = Field(min_length=1, max_length=100_000)
    model: str | None = Field(default=None, max_length=128)
    role: str | None = Field(default="coding", max_length=32)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0, le=128_000)


class UsageBreakdownItem(BaseModel):
    """Aggregated usage row grouped by date, provider, and model."""

    date: str
    provider: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class UsageSummaryResponse(BaseModel):
    """Aggregated LLM usage and cost summary."""

    total_calls: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    breakdown: list[UsageBreakdownItem]


def format_sse_event(event: str, data: dict[str, Any]) -> str:
    """Format an SSE frame with event name and JSON payload."""
    import json

    return f"event: {event}\ndata: {json.dumps(data)}\n\n"
