"""Unit tests for SearchProviders, SearchService, BrowserService, and retention purge."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.db.models import PageCache, SearchCache
from app.errors import BadRequestError
from app.research.browser.client import BrowserService
from app.research.retention import purge_expired_research_data
from app.research.search.base import SearchResult
from app.research.search.providers import (
    BraveSearchProvider,
    DuckDuckGoLiteSearchProvider,
    FakeSearchProvider,
    SearXNGSearchProvider,
    TavilySearchProvider,
)
from app.research.search.service import SearchService, canonicalize_url


async def test_search_providers_adapters() -> None:
    # SearXNG
    searx = SearXNGSearchProvider(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={"results": [{"title": "Py", "url": "https://python.org", "content": "Docs"}]},
            )
        )
    )
    assert (await searx.search("python"))[0].provider == "searxng"

    # DuckDuckGo Lite
    ddg_html = (
        '<div class="result"><a class="result__a" href="https://docs.python.org/3/">Python</a>'
        '<a class="result__snippet">Official docs</a></div>'
    )
    ddg = DuckDuckGoLiteSearchProvider(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=ddg_html))
    )
    assert (await ddg.search("python"))[0].title == "Python"

    # Brave
    brave = BraveSearchProvider(
        api_key="bk",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {"title": "Brave", "url": "https://brave.com", "description": "B"}
                        ]
                    }
                },
            )
        ),
    )
    assert (await brave.search("brave"))[0].provider == "brave"

    # Tavily
    tavily = TavilySearchProvider(
        api_key="tk",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={"results": [{"title": "Tav", "url": "https://tavily.com", "content": "T"}]},
            )
        ),
    )
    assert (await tavily.search("tavily"))[0].provider == "tavily"


async def test_search_service_canonicalize_dedupe_secrets_cache_and_fallback(app: object) -> None:
    assert (
        canonicalize_url("https://DOCS.python.org/3/?utm_source=x&a=1#top")
        == "https://docs.python.org/3?a=1"
    )

    failing_primary = FakeSearchProvider(fail_with=RuntimeError("down"))
    fallback = FakeSearchProvider(
        default_results=[
            SearchResult(
                title="A",
                url="https://docs.python.org/3/?utm_source=1",
                snippet="s",
                rank=1,
                provider="fake",
            ),
            SearchResult(
                title="A dup",
                url="https://docs.python.org/3/",
                snippet="s",
                rank=2,
                provider="fake",
            ),
            SearchResult(
                title="Blocked", url="https://evil.example/x", snippet="s", rank=3, provider="fake"
            ),
        ]
    )
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    svc = SearchService(
        primary=failing_primary,
        fallback=fallback,
        session_factory=session_factory,
        domain_denylist=["evil.example"],
        known_secrets=["my-super-secret-token"],
    )

    with pytest.raises(BadRequestError):
        await svc.search("how to use sk-1234567890abcdef1234")
    with pytest.raises(BadRequestError):
        await svc.search("leak my-super-secret-token")

    res1, from_cache1, _ = await svc.search("python docs")
    assert from_cache1 is False
    assert len(res1) == 1  # deduped + denylisted

    res2, from_cache2, _ = await svc.search("python docs")
    assert from_cache2 is True
    assert len(res2) == 1


async def test_browser_service_client_and_retention(app: object) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/sessions/open":
            return httpx.Response(
                200,
                json={
                    "session_id": "s1",
                    "url": "https://example.com",
                    "title": "Ex",
                    "markdown": "# Hello",
                    "elements": [{"id": 1, "role": "button", "label": "Submit", "is_submit": True}],
                },
            )
        if req.url.path == "/sessions/s1/click":
            return httpx.Response(200, json={"requires_approval": True, "reason": "Form submit"})
        if req.url.path == "/sessions/s1/screenshot":
            return httpx.Response(200, json={"image_b64": "AAAA", "url": "https://example.com"})
        return httpx.Response(200, json={"status": "closed"})

    bs = BrowserService(transport=httpx.MockTransport(handler))
    snap = await bs.open("https://example.com")
    assert snap.session_id == "s1"
    click_res = await bs.click("s1", 1)
    assert click_res["requires_approval"] is True
    img, _ = await bs.screenshot("s1")
    assert img == "AAAA"
    await bs.close("s1")

    # Retention job purges expired rows
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    past = datetime.now(UTC) - timedelta(days=10)
    async with session_factory() as session:
        session.add(SearchCache(cache_key="k1", provider="fake", results_json=[], expires_at=past))
        session.add(
            PageCache(
                canonical_url="https://x.com",
                content_hash="h",
                content_type="text/html",
                text_body="old",
                expires_at=past,
            )
        )
        await session.commit()

    purged = await purge_expired_research_data(session_factory, chunk_ttl_days=7)
    assert purged["search_cache_deleted"] >= 1
    assert purged["page_cache_deleted"] >= 1
