"""Abstract base class for all LLM provider adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from app.llm.types import LLMRequest, LLMResponse, ModelInfo, StreamChunk


class LLMProvider(ABC):
    """Provider-agnostic interface implemented by all LLM adapters."""

    name: str

    @abstractmethod
    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Execute a non-streaming completion request."""
        ...

    @abstractmethod
    def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Execute a streaming completion request yielding normalized chunks."""
        ...

    @abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        """Return models supported by this provider."""
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        """Verify provider connectivity and credentials."""
        ...
