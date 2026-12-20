"""Abstract SearchProvider interface and normalized SearchResult model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, HttpUrl

Recency = Literal["day", "week", "month", "year"]


class SearchResult(BaseModel):
    """Normalized web search result."""

    title: str
    url: HttpUrl
    snippet: str = ""
    rank: int = 1
    published_at: datetime | None = None
    provider: str


class SearchProvider(ABC):
    """Interface implemented by all search provider adapters."""

    name: str

    @abstractmethod
    async def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> list[SearchResult]:
        """Execute a search query and return normalized results."""
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        """Verify provider connectivity and credentials."""
        ...
