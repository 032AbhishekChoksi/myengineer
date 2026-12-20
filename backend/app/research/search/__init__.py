"""Web search providers and SearchService."""

from app.research.search.base import Recency, SearchProvider, SearchResult
from app.research.search.providers import (
    BraveSearchProvider,
    DuckDuckGoLiteSearchProvider,
    FakeSearchProvider,
    SearXNGSearchProvider,
    TavilySearchProvider,
)
from app.research.search.service import SearchService, canonicalize_url

__all__ = [
    "BraveSearchProvider",
    "DuckDuckGoLiteSearchProvider",
    "FakeSearchProvider",
    "Recency",
    "SearchProvider",
    "SearchResult",
    "SearchService",
    "SearXNGSearchProvider",
    "TavilySearchProvider",
    "canonicalize_url",
]
