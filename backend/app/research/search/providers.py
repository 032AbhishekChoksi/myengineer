"""Concrete SearchProvider implementations: SearXNG, DuckDuckGo Lite, Brave, Tavily, Fake."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser

from app.errors import AppError
from app.research.search.base import Recency, SearchProvider, SearchResult


class SearchProviderError(AppError):
    """Raised when an upstream search provider request fails."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(code="search_provider_error", message=message, status_code=502)
        self.provider = provider


class FakeSearchProvider(SearchProvider):
    """Deterministic scripted search provider for unit and integration tests."""

    name = "fake"

    def __init__(
        self,
        *,
        results_by_query: dict[str, list[SearchResult]] | None = None,
        default_results: Sequence[SearchResult] | None = None,
        healthy: bool = True,
        fail_with: Exception | None = None,
    ) -> None:
        self._by_query = results_by_query or {}
        self._default = list(default_results) if default_results is not None else []
        self._healthy = healthy
        self._fail_with = fail_with
        self.queries: list[str] = []

    async def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> list[SearchResult]:
        self.queries.append(query)
        if self._fail_with is not None:
            raise self._fail_with
        items = self._by_query.get(query, self._default)
        return list(items)[:max_results]

    async def health_check(self) -> bool:
        return self._healthy


class SearXNGSearchProvider(SearchProvider):
    """Self-hostable SearXNG JSON API adapter."""

    name = "searxng"

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:8080",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    async def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> list[SearchResult]:
        params: dict[str, Any] = {"q": query, "format": "json"}
        if recency:
            params["time_range"] = recency
        if region:
            params["language"] = region

        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, timeout=10.0, transport=self._transport
            ) as client:
                resp = await client.get("/search", params=params)
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchProviderError(str(exc), provider=self.name) from exc

        data = resp.json()
        out: list[SearchResult] = []
        for idx, item in enumerate((data.get("results") or [])[:max_results], 1):
            url = item.get("url")
            if not url:
                continue
            out.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=str(item.get("content") or ""),
                    rank=idx,
                    provider=self.name,
                )
            )
        return out

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, timeout=5.0, transport=self._transport
            ) as client:
                resp = await client.get("/healthz")
                return resp.status_code < 500
        except httpx.HTTPError:
            return False


class DuckDuckGoLiteSearchProvider(SearchProvider):
    """Keyless DuckDuckGo HTML Lite adapter for local development without API keys."""

    name = "duckduckgo"

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> list[SearchResult]:
        _ = (recency, region)
        try:
            async with httpx.AsyncClient(
                timeout=10.0,
                transport=self._transport,
                headers={"User-Agent": "MyEngineerBot/1.0"},
            ) as client:
                resp = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchProviderError(str(exc), provider=self.name) from exc

        tree = LexborHTMLParser(resp.text)
        out: list[SearchResult] = []
        for idx, node in enumerate(tree.css("div.result")[:max_results], 1):
            a_tag = node.css_first("a.result__a")
            if a_tag is None:
                continue
            href = a_tag.attributes.get("href") or ""
            if "uddg=" in href:
                qs = parse_qs(urlsplit(href).query)
                href = unquote((qs.get("uddg") or [href])[0])
            if not href.startswith(("http://", "https://")):
                continue
            snip_node = node.css_first("a.result__snippet")
            out.append(
                SearchResult(
                    title=a_tag.text(strip=True) or href,
                    url=href,
                    snippet=snip_node.text(strip=True) if snip_node else "",
                    rank=idx,
                    provider=self.name,
                )
            )
        return out

    async def health_check(self) -> bool:
        try:
            res = await self.search("python", max_results=1)
            return len(res) >= 0
        except Exception:
            return False


class BraveSearchProvider(SearchProvider):
    """Brave Web Search REST API v1 adapter."""

    name = "brave"

    def __init__(
        self,
        *,
        api_key: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._transport = transport

    async def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> list[SearchResult]:
        params: dict[str, Any] = {"q": query, "count": min(20, max_results)}
        if recency:
            freshness_map = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}
            params["freshness"] = freshness_map[recency]
        if region:
            params["country"] = region

        try:
            async with httpx.AsyncClient(
                base_url="https://api.search.brave.com",
                timeout=10.0,
                transport=self._transport,
                headers={"X-Subscription-Token": self._api_key, "Accept": "application/json"},
            ) as client:
                resp = await client.get("/res/v1/web/search", params=params)
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchProviderError(str(exc), provider=self.name) from exc

        data = resp.json()
        results = (data.get("web") or {}).get("results") or []
        out: list[SearchResult] = []
        for idx, item in enumerate(results[:max_results], 1):
            url = item.get("url")
            if not url:
                continue
            out.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=str(item.get("description") or ""),
                    rank=idx,
                    provider=self.name,
                )
            )
        return out

    async def health_check(self) -> bool:
        try:
            await self.search("test", max_results=1)
            return True
        except Exception:
            return False


class TavilySearchProvider(SearchProvider):
    """Tavily Search API adapter."""

    name = "tavily"

    def __init__(
        self,
        *,
        api_key: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._transport = transport

    async def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> list[SearchResult]:
        _ = region
        payload: dict[str, Any] = {
            "api_key": self._api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
        }
        if recency == "day":
            payload["days"] = 1
        elif recency == "week":
            payload["days"] = 7
        elif recency == "month":
            payload["days"] = 30

        try:
            async with httpx.AsyncClient(
                base_url="https://api.tavily.com",
                timeout=15.0,
                transport=self._transport,
            ) as client:
                resp = await client.post("/search", json=payload)
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchProviderError(str(exc), provider=self.name) from exc

        data = resp.json()
        out: list[SearchResult] = []
        for idx, item in enumerate((data.get("results") or [])[:max_results], 1):
            url = item.get("url")
            if not url:
                continue
            out.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=str(item.get("content") or ""),
                    rank=idx,
                    provider=self.name,
                )
            )
        return out

    async def health_check(self) -> bool:
        try:
            await self.search("test", max_results=1)
            return True
        except Exception:
            return False


class GoogleSearchProvider(SearchProvider):
    """Google Custom Search JSON API adapter."""

    name = "google"

    def __init__(
        self,
        *,
        api_key: str,
        cse_id: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._cse_id = cse_id
        self._transport = transport

    async def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: Recency | None = None,
        region: str | None = None,
    ) -> list[SearchResult]:
        if not self._api_key or not self._cse_id:
            raise SearchProviderError(
                "Google Custom Search requires both api_key and cse_id",
                provider=self.name,
            )
        params: dict[str, Any] = {
            "key": self._api_key,
            "cx": self._cse_id,
            "q": query,
            "num": max(1, min(10, max_results)),
        }
        if recency:
            date_map = {"day": "d1", "week": "w1", "month": "m1", "year": "y1"}
            params["dateRestrict"] = date_map[recency]
        if region:
            params["gl"] = region

        try:
            async with httpx.AsyncClient(
                base_url="https://www.googleapis.com",
                timeout=10.0,
                transport=self._transport,
            ) as client:
                resp = await client.get("/customsearch/v1", params=params)
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchProviderError(str(exc), provider=self.name) from exc

        data = resp.json()
        items = data.get("items") or []
        out: list[SearchResult] = []
        for idx, item in enumerate(items[:max_results], 1):
            url = item.get("link")
            if not url:
                continue
            out.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=str(item.get("snippet") or ""),
                    rank=idx,
                    provider=self.name,
                )
            )
        return out

    async def health_check(self) -> bool:
        try:
            await self.search("test", max_results=1)
            return True
        except Exception:
            return False
