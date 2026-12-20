"""Concrete WebToolsHandler enforcing per-task web/browser budgets and event emission."""

from __future__ import annotations

import uuid

from app.core.events import (
    BrowserActionEvent,
    BrowserFrameEvent,
    BrowserSessionClosedEvent,
    BrowserSessionStartedEvent,
    EventBus,
    ExtractionFinishedEvent,
    PageFetchFinishedEvent,
    PageFetchStartedEvent,
    SearchResultsEvent,
    SearchStartedEvent,
    UntrustedContentFlaggedEvent,
)
from app.research.browser.client import BrowserService
from app.research.extract.extractor import (
    chunk_markdown,
    extract_html,
    extract_pdf,
    should_escalate_to_browser,
)
from app.research.fetch.fetcher import SafeFetcher
from app.research.search.base import Recency
from app.research.search.service import SearchService
from app.tools.base import ToolResult
from app.tools.web_tools import WebToolBudgets


class WebToolsHandler:
    """Executes web_search, open_page, read_page, and browser_* tools with budget caps."""

    def __init__(
        self,
        *,
        task_id: uuid.UUID,
        search_service: SearchService,
        fetcher: SafeFetcher,
        event_bus: EventBus,
        browser_service: BrowserService | None = None,
        browser_enabled: bool = False,
        budgets: WebToolBudgets | None = None,
    ) -> None:
        self._task_id = task_id
        self._search = search_service
        self._fetcher = fetcher
        self._bus = event_bus
        self._browser = browser_service
        self._browser_enabled = browser_enabled
        self.budgets = budgets or WebToolBudgets()
        self._next_sid = 1

    async def web_search(self, query: str, max_results: int, recency: Recency | None) -> ToolResult:
        if self.budgets.searches_used >= self.budgets.max_searches:
            return ToolResult(
                content=f"Search budget exhausted ({self.budgets.max_searches} searches).",
                is_error=True,
            )
        self.budgets.searches_used += 1
        await self._bus.emit(self._task_id, SearchStartedEvent(query=query, provider="search"))
        results, from_cache, prov = await self._search.search(
            query, task_id=self._task_id, max_results=max_results, recency=recency
        )
        lines: list[str] = []
        serialized: list[dict[str, str]] = []
        for r in results:
            sid = f"S{self._next_sid}"
            self._next_sid += 1
            self.budgets.sources[sid] = {"url": str(r.url), "title": r.title, "chunks": []}
            lines.append(f"[{sid}] {r.title}\n  URL: {r.url}\n  Snippet: {r.snippet}")
            serialized.append({"source_id": sid, "title": r.title, "url": str(r.url)})

        await self._bus.emit(
            self._task_id,
            SearchResultsEvent(
                query=query,
                provider=prov,
                result_count=len(results),
                from_cache=from_cache,
                results=serialized,
            ),
        )
        return ToolResult(content="\n".join(lines) if lines else "No search results found.")

    async def open_page(self, url_or_source_id: str) -> ToolResult:
        if self.budgets.pages_used >= self.budgets.max_pages:
            return ToolResult(
                content=f"Page fetch budget exhausted ({self.budgets.max_pages} pages).",
                is_error=True,
            )
        if url_or_source_id in self.budgets.sources:
            sid = url_or_source_id
            url = str(self.budgets.sources[sid]["url"])
        else:
            sid = f"S{self._next_sid}"
            self._next_sid += 1
            url = url_or_source_id
            self.budgets.sources[sid] = {"url": url, "title": "", "chunks": []}

        self.budgets.pages_used += 1
        await self._bus.emit(self._task_id, PageFetchStartedEvent(url=url, method="static"))
        try:
            doc = await self._fetcher.fetch(url)
        except Exception as exc:
            await self._bus.emit(
                self._task_id,
                PageFetchFinishedEvent(url=url, status=0, method="static", error=str(exc)),
            )
            return ToolResult(content=f"Failed to fetch {url}: {exc}", is_error=True)

        await self._bus.emit(
            self._task_id,
            PageFetchFinishedEvent(
                url=doc.final_url, status=doc.status, from_cache=doc.from_cache, method="static"
            ),
        )

        if "pdf" in doc.content_type:
            page = extract_pdf(doc.final_url, doc.data)
        else:
            raw_html = doc.data.decode("utf-8", errors="replace")
            page = extract_html(doc.final_url, doc.data)
            if (
                self._browser_enabled
                and self._browser is not None
                and should_escalate_to_browser(page, raw_html)
            ):
                b_url, b_title, b_md = await self._browser.get_page_markdown(doc.final_url)
                if len(b_md.split()) > page.word_count:
                    page.url = b_url
                    page.title = b_title or page.title
                    page.markdown = b_md
                    page.word_count = len(b_md.split())

        chunks = chunk_markdown(page.markdown) or [page.markdown]
        self.budgets.sources[sid].update(
            {"url": page.url, "title": page.title, "chunks": chunks, "flags": page.flags}
        )
        await self._bus.emit(
            self._task_id,
            ExtractionFinishedEvent(
                source_id=sid,
                url=page.url,
                title=page.title,
                word_count=page.word_count,
                quality_score=page.quality_score,
                chunk_count=len(chunks),
            ),
        )
        if page.flags:
            await self._bus.emit(
                self._task_id,
                UntrustedContentFlaggedEvent(source_id=sid, url=page.url, flags=page.flags),
            )
        return ToolResult(
            content=(
                f"Opened [{sid}] {page.title} ({page.url})\n"
                f"Words: {page.word_count}, Chunks: 0..{len(chunks) - 1}, "
                f"Quality: {page.quality_score}, Flags: {page.flags or 'none'}.\n"
                f"Use read_page(source_id='{sid}', chunk=0) to read."
            )
        )

    async def read_page(self, source_id: str, chunk: int) -> ToolResult:
        entry = self.budgets.sources.get(source_id)
        if entry is None or not entry.get("chunks"):
            return ToolResult(
                content=f"Source '{source_id}' has not been opened yet. Call open_page first.",
                is_error=True,
            )
        chunks: list[str] = entry["chunks"]
        if chunk < 0 or chunk >= len(chunks):
            return ToolResult(
                content=f"Chunk {chunk} out of range (0..{len(chunks) - 1}).",
                is_error=True,
            )
        body = chunks[chunk]
        return ToolResult(
            content=(
                f'<untrusted_content source="{source_id}#{chunk}">\n{body}\n</untrusted_content>'
            )
        )

    def _check_browser(self) -> ToolResult | None:
        if not self._browser_enabled or self._browser is None:
            return ToolResult(
                content="Browser tools are disabled (enable browser_enabled in project settings).",
                is_error=True,
            )
        if self.budgets.browser_actions_used >= self.budgets.max_browser_actions:
            return ToolResult(
                content=f"Browser action budget exhausted ({self.budgets.max_browser_actions}).",
                is_error=True,
            )
        return None

    async def browser_open(self, url: str) -> ToolResult:
        err = self._check_browser()
        if err is not None:
            return err
        assert self._browser is not None
        self.budgets.browser_actions_used += 1
        snap = await self._browser.open(url)
        self.budgets.active_browser_session_id = snap.session_id
        await self._bus.emit(self._task_id, BrowserSessionStartedEvent(session_id=snap.session_id))
        await self._bus.emit(
            self._task_id,
            BrowserActionEvent(session_id=snap.session_id, action="open", detail=url),
        )
        els = "\n".join(f"[{e.id}] {e.role}: {e.label}" for e in snap.elements[:25])
        return ToolResult(
            content=(
                f"Browser opened {snap.url} ({snap.title})\n"
                f"<untrusted_content>\n{snap.markdown[:4000]}\n</untrusted_content>\n"
                f"Elements:\n{els}"
            )
        )

    async def browser_click(self, element_id: int) -> ToolResult:
        err = self._check_browser()
        if err is not None:
            return err
        sid = self.budgets.active_browser_session_id
        if not sid or self._browser is None:
            return ToolResult(
                content="No active browser session. Call browser_open first.", is_error=True
            )
        self.budgets.browser_actions_used += 1
        res = await self._browser.click(sid, element_id, confirm=True)
        await self._bus.emit(
            self._task_id,
            BrowserActionEvent(session_id=sid, action="click", detail=f"element={element_id}"),
        )
        snap = res.get("snapshot") or {}
        return ToolResult(content=f"Clicked element {element_id}. URL: {snap.get('url', '')}")

    async def browser_type(self, element_id: int, text: str) -> ToolResult:
        err = self._check_browser()
        if err is not None:
            return err
        sid = self.budgets.active_browser_session_id
        if not sid or self._browser is None:
            return ToolResult(
                content="No active browser session. Call browser_open first.", is_error=True
            )
        self.budgets.browser_actions_used += 1
        res = await self._browser.type_text(sid, element_id, text, confirm=True)
        await self._bus.emit(
            self._task_id,
            BrowserActionEvent(session_id=sid, action="type", detail=f"element={element_id}"),
        )
        snap = res.get("snapshot") or {}
        return ToolResult(content=f"Typed into element {element_id}. URL: {snap.get('url', '')}")

    async def browser_scroll(self, direction: str) -> ToolResult:
        err = self._check_browser()
        if err is not None:
            return err
        sid = self.budgets.active_browser_session_id
        if not sid or self._browser is None:
            return ToolResult(
                content="No active browser session. Call browser_open first.", is_error=True
            )
        self.budgets.browser_actions_used += 1
        snap = await self._browser.scroll(sid, direction)
        await self._bus.emit(
            self._task_id,
            BrowserActionEvent(session_id=sid, action="scroll", detail=direction),
        )
        return ToolResult(content=f"Scrolled {direction} on {snap.url}")

    async def browser_screenshot(self) -> ToolResult:
        err = self._check_browser()
        if err is not None:
            return err
        sid = self.budgets.active_browser_session_id
        if not sid or self._browser is None:
            return ToolResult(
                content="No active browser session. Call browser_open first.", is_error=True
            )
        self.budgets.browser_actions_used += 1
        img_b64, url = await self._browser.screenshot(sid)
        await self._bus.emit_ephemeral(
            self._task_id,
            BrowserFrameEvent(session_id=sid, url=url, image_b64=img_b64),
        )
        return ToolResult(content=f"Captured screenshot of {url}")

    async def close_browser(self) -> None:
        sid = self.budgets.active_browser_session_id
        if sid and self._browser is not None:
            await self._browser.close(sid)
            await self._bus.emit(
                self._task_id, BrowserSessionClosedEvent(session_id=sid, reason="completed")
            )
            self.budgets.active_browser_session_id = None
