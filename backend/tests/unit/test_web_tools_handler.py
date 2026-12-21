"""Unit tests for WebToolsHandler, BrowserService, and web/browser tools."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import FastAPI
from httpx import AsyncClient

from app.core.events import EventBus
from app.research.browser.client import BrowserService
from app.research.fetch.fetcher import FetchedDocument, SafeFetcher
from app.research.handler import WebToolsHandler
from app.research.search.base import SearchResult
from app.research.search.providers import FakeSearchProvider
from app.research.search.service import SearchService
from app.sandbox.fake_sandbox import FakeSandbox
from app.tools.base import ToolContext
from app.tools.web_tools import (
    BrowserClickArgs,
    BrowserClickTool,
    BrowserOpenArgs,
    BrowserOpenTool,
    BrowserScreenshotArgs,
    BrowserScreenshotTool,
    BrowserScrollArgs,
    BrowserScrollTool,
    BrowserTypeArgs,
    BrowserTypeTool,
    OpenPageArgs,
    OpenPageTool,
    ReadPageArgs,
    ReadPageTool,
    WebSearchArgs,
    WebSearchTool,
    WebToolBudgets,
)


def _mock_browser_transport() -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/sessions/open":
            return httpx.Response(
                200,
                json={
                    "session_id": "sess-1",
                    "url": "https://example.org",
                    "title": "Example",
                    "markdown": "# Example\n\nHello browser world.",
                    "elements": [
                        {
                            "id": 1,
                            "role": "button",
                            "label": "Submit",
                            "tag": "button",
                            "href": None,
                        }
                    ],
                },
            )
        if path.endswith(("/snapshot", "/scroll")):
            return httpx.Response(
                200,
                json={
                    "session_id": "sess-1",
                    "url": "https://example.org",
                    "title": "Example",
                    "markdown": "# Example\n\nHello browser world.",
                    "elements": [
                        {
                            "id": 1,
                            "role": "button",
                            "label": "Submit",
                            "tag": "button",
                            "href": None,
                        }
                    ],
                },
            )
        if path.endswith("/screenshot"):
            return httpx.Response(200, json={"url": "https://example.org", "image_b64": "ZmFrZQ=="})
        if path.endswith(("/click", "/type", "/close")):
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"detail": "not found"})

    return httpx.MockTransport(_handler)


class _StubFetcher(SafeFetcher):
    def __init__(self) -> None:
        super().__init__(transport=httpx.MockTransport(lambda _req: httpx.Response(200)))

    async def fetch(
        self, url: str, *, session: object = None, skip_robots: bool = False
    ) -> FetchedDocument:
        html = (
            b"<html><head><title>Doc</title></head><body><main>"
            b"<h1>Guide</h1><p>Static content for testing read_page and open_page.</p>"
            b"</main></body></html>"
        )
        return FetchedDocument(
            url=url,
            final_url=url,
            status=200,
            content_type="text/html",
            data=html,
            fetched_at=datetime.now(UTC),
            redirect_chain=[],
            from_cache=False,
        )


async def test_web_tools_handler_search_open_read_and_budgets(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    proj = (await client.post("/api/projects", json={"name": "web-handler-proj"})).json()
    task = (
        await client.post(
            f"/api/projects/{proj['id']}/tasks",
            json={"goal": "Test web tools", "model": "fake/fake-coding"},
        )
    ).json()
    task_id = uuid.UUID(task["id"])
    bus: EventBus = app.state.event_bus
    provider = FakeSearchProvider(
        results_by_query={
            "fastapi": [
                SearchResult(
                    title="FastAPI Docs",
                    url="https://fastapi.tiangolo.com/",  # type: ignore[arg-type]
                    snippet="FastAPI framework",
                    rank=1,
                    provider="fake",
                )
            ]
        }
    )
    search_svc = SearchService(primary=provider)
    browser_svc = BrowserService(transport=_mock_browser_transport())
    handler = WebToolsHandler(
        task_id=task_id,
        search_service=search_svc,
        fetcher=_StubFetcher(),
        event_bus=bus,
        browser_service=browser_svc,
        browser_enabled=True,
        budgets=WebToolBudgets(max_searches=1, max_pages=1, max_browser_actions=5),
    )

    ctx = ToolContext(
        sandbox=FakeSandbox(tmp_path),
        workspace_root=tmp_path,
        task_id=task_id,
        step=1,
        web_tools_handler=handler,
    )

    res_s = await WebSearchTool().run(WebSearchArgs(query="fastapi", max_results=3), ctx)
    assert not res_s.is_error
    assert "[S1]" in res_s.content

    # Second search exceeds max_searches=1
    res_s2 = await WebSearchTool().run(WebSearchArgs(query="other"), ctx)
    assert res_s2.is_error
    assert "budget exhausted" in res_s2.content.lower()

    res_open = await OpenPageTool().run(OpenPageArgs(url_or_source_id="S1"), ctx)
    assert not res_open.is_error
    assert "chunks" in res_open.content.lower()

    # Second open exceeds max_pages=1
    res_open2 = await OpenPageTool().run(OpenPageArgs(url_or_source_id="https://example.org"), ctx)
    assert res_open2.is_error

    res_read = await ReadPageTool().run(ReadPageArgs(source_id="S1", chunk=0), ctx)
    assert not res_read.is_error
    assert '<untrusted_content source="S1#0">' in res_read.content

    res_read_bad = await ReadPageTool().run(ReadPageArgs(source_id="S99", chunk=0), ctx)
    assert res_read_bad.is_error

    # Browser tools
    b_open = await BrowserOpenTool().run(BrowserOpenArgs(url="https://example.org"), ctx)
    assert not b_open.is_error
    assert "Example" in b_open.content

    b_click = await BrowserClickTool().run(BrowserClickArgs(element_id=1), ctx)
    assert not b_click.is_error

    b_type = await BrowserTypeTool().run(BrowserTypeArgs(element_id=1, text="hello"), ctx)
    assert not b_type.is_error

    b_scroll = await BrowserScrollTool().run(BrowserScrollArgs(direction="down"), ctx)
    assert not b_scroll.is_error

    b_shot = await BrowserScreenshotTool().run(BrowserScreenshotArgs(), ctx)
    assert not b_shot.is_error
    assert json.loads(json.dumps({"ok": True}))["ok"]
    await handler.close_browser()


async def test_commercial_search_providers_with_mock_transport() -> None:
    from app.research.search.providers import (
        BraveSearchProvider,
        GoogleSearchProvider,
        SearXNGSearchProvider,
        TavilySearchProvider,
    )

    searx_t = httpx.MockTransport(
        lambda _r: httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "SearX Result",
                        "url": "https://example.org/searx",
                        "content": "SearX snippet",
                    }
                ]
            },
        )
    )
    searx = SearXNGSearchProvider(base_url="http://searx:8080", transport=searx_t)
    assert len(await searx.search("q", max_results=3)) == 1
    assert await searx.health_check() is True

    brave_t = httpx.MockTransport(
        lambda _r: httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "Brave Result",
                            "url": "https://example.org/brave",
                            "description": "Brave snippet",
                        }
                    ]
                }
            },
        )
    )
    brave = BraveSearchProvider(api_key="brave-key", transport=brave_t)
    assert len(await brave.search("q", max_results=3)) == 1
    assert await brave.health_check() is True

    tavily_t = httpx.MockTransport(
        lambda _r: httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Tavily Result",
                        "url": "https://example.org/tavily",
                        "content": "Tavily snippet",
                    }
                ]
            },
        )
    )
    tavily = TavilySearchProvider(api_key="tavily-key", transport=tavily_t)
    assert len(await tavily.search("q", max_results=3)) == 1
    assert await tavily.health_check() is True

    google_t = httpx.MockTransport(
        lambda _r: httpx.Response(
            200,
            json={
                "items": [
                    {
                        "title": "Google Result",
                        "link": "https://example.org/google",
                        "snippet": "Google CSE snippet",
                    }
                ]
            },
        )
    )
    google = GoogleSearchProvider(api_key="g-key", cse_id="cx-123", transport=google_t)
    g_res = await google.search("q", max_results=3, recency="week", region="us")
    assert len(g_res) == 1 and g_res[0].provider == "google"
    assert await google.health_check() is True


async def test_google_search_settings_api(client: AsyncClient) -> None:
    r_put = await client.put(
        "/api/settings/search",
        json={
            "provider": "google",
            "google_api_key": "secret-g-key",
            "google_cse_id": "cx-999",
        },
    )
    assert r_put.status_code == 200
    body = r_put.json()
    assert body["provider"] == "google"
    assert body["google_configured"] is True
    assert body["google_api_key"] is None
    assert body["google_cse_id"] == "cx-999"

    # Saving again without google_api_key preserves the stored key
    r_put2 = await client.put(
        "/api/settings/search",
        json={"provider": "google", "google_cse_id": "cx-999", "max_searches": 10},
    )
    assert r_put2.status_code == 200
    assert r_put2.json()["google_configured"] is True


async def test_browser_service_error_handling_and_disabled_handler(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    import pytest

    from app.research.browser.client import BrowserWorkerError

    err_t = httpx.MockTransport(lambda _r: httpx.Response(500, json={"detail": "boom"}))
    bs = BrowserService(transport=err_t)
    with pytest.raises(BrowserWorkerError):
        await bs.open("https://example.org")
    with pytest.raises(BrowserWorkerError):
        await bs.snapshot("s1")
    with pytest.raises(BrowserWorkerError):
        await bs.click("s1", 1)
    with pytest.raises(BrowserWorkerError):
        await bs.type_text("s1", 1, "x")
    with pytest.raises(BrowserWorkerError):
        await bs.scroll("s1", "down")
    with pytest.raises(BrowserWorkerError):
        await bs.screenshot("s1")
    await bs.close("s1")  # close swallows HTTP errors gracefully

    proj = (await client.post("/api/projects", json={"name": "web-disabled-proj"})).json()
    task = (
        await client.post(
            f"/api/projects/{proj['id']}/tasks",
            json={"goal": "Test disabled browser", "model": "fake/fake-coding"},
        )
    ).json()
    task_id = uuid.UUID(task["id"])
    handler = WebToolsHandler(
        task_id=task_id,
        search_service=SearchService(primary=FakeSearchProvider()),
        fetcher=_StubFetcher(),
        event_bus=app.state.event_bus,
        browser_service=None,
        browser_enabled=False,
    )
    res = await handler.browser_open("https://example.org")
    assert res.is_error
    res_c = await handler.browser_click(1)
    assert res_c.is_error
    res_t = await handler.browser_type(1, "x")
    assert res_t.is_error
    res_s = await handler.browser_scroll("down")
    assert res_s.is_error
    res_sc = await handler.browser_screenshot()
    assert res_sc.is_error
