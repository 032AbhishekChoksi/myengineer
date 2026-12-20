"""Phase 5 web research and browser tools with per-task budget enforcement."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, cast

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolContext, ToolResult, ToolRisk


@dataclass
class WebToolBudgets:
    """Per-task limits for web search, page fetches, and browser actions."""

    max_searches: int = 8
    max_pages: int = 15
    max_browser_actions: int = 30
    searches_used: int = 0
    pages_used: int = 0
    browser_actions_used: int = 0
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_browser_session_id: str | None = None


class WebSearchArgs(BaseModel):
    query: str = Field(description="Focused web search query")
    max_results: int = Field(default=5, ge=1, le=10)
    recency: Literal["day", "week", "month", "year"] | None = None


class WebSearchTool(Tool):
    name = "web_search"
    description = (
        "Search the web and return titles, URLs, snippets, and source_ids (never raw page bodies)."
    )
    args_model = WebSearchArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(WebSearchArgs, args)
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(
                content="Web search is not configured in this context.", is_error=True
            )
        return cast(ToolResult, await handler.web_search(a.query, a.max_results, a.recency))


class OpenPageArgs(BaseModel):
    url_or_source_id: str = Field(description="URL or source_id from web_search")


class OpenPageTool(Tool):
    name = "open_page"
    description = (
        "Fetch, sanitize, and chunk a web page or PDF. Returns title, stats, and chunk index only."
    )
    args_model = OpenPageArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(OpenPageArgs, args)
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(
                content="Page fetching is not configured in this context.", is_error=True
            )
        return cast(ToolResult, await handler.open_page(a.url_or_source_id))


class ReadPageArgs(BaseModel):
    source_id: str = Field(description="Source ID returned by web_search or open_page")
    chunk: int = Field(default=0, ge=0, description="0-indexed chunk number")


class ReadPageTool(Tool):
    name = "read_page"
    description = "Read a single paginated chunk of an opened source."
    args_model = ReadPageArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(ReadPageArgs, args)
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(
                content="Page reading is not configured in this context.", is_error=True
            )
        return cast(ToolResult, await handler.read_page(a.source_id, a.chunk))


class ResearchArgs(BaseModel):
    question: str = Field(description="Research question to investigate and cite")
    depth: Literal["quick", "standard"] = "standard"


class ResearchTool(Tool):
    name = "research"
    description = (
        "Run the bounded Researcher pipeline (search, fetch, tool-less distill, synthesize, "
        "and validate citations). Preferred way to consume web information."
    )
    args_model = ResearchArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(ResearchArgs, args)
        if ctx.research_runner is None:
            return ToolResult(content="Research pipeline is not configured.", is_error=True)
        summary = await ctx.research_runner(a.question, a.depth)
        return ToolResult(content=summary)


class BrowserOpenArgs(BaseModel):
    url: str = Field(description="Public http(s) URL to open in isolated browser")


class BrowserOpenTool(Tool):
    name = "browser_open"
    description = (
        "Open a URL in the isolated browser worker and return a numbered element snapshot."
    )
    args_model = BrowserOpenArgs
    risk: ToolRisk = "write"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(BrowserOpenArgs, args)
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(content="Browser worker is not configured.", is_error=True)
        return cast(ToolResult, await handler.browser_open(a.url))


class BrowserClickArgs(BaseModel):
    element_id: int = Field(ge=1, description="Element ID from the latest snapshot")


class BrowserClickTool(Tool):
    name = "browser_click"
    description = "Click an element by its snapshot ID. Form submissions require approval."
    args_model = BrowserClickArgs
    risk: ToolRisk = "dangerous"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(BrowserClickArgs, args)
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(content="Browser worker is not configured.", is_error=True)
        return cast(ToolResult, await handler.browser_click(a.element_id))


class BrowserTypeArgs(BaseModel):
    element_id: int = Field(ge=1, description="Input element ID from the latest snapshot")
    text: str = Field(description="Text to type")


class BrowserTypeTool(Tool):
    name = "browser_type"
    description = (
        "Type text into an input element by snapshot ID. Password fields require approval."
    )
    args_model = BrowserTypeArgs
    risk: ToolRisk = "dangerous"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(BrowserTypeArgs, args)
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(content="Browser worker is not configured.", is_error=True)
        return cast(ToolResult, await handler.browser_type(a.element_id, a.text))


class BrowserScrollArgs(BaseModel):
    direction: Literal["up", "down"] = "down"


class BrowserScrollTool(Tool):
    name = "browser_scroll"
    description = "Scroll the active browser page up or down."
    args_model = BrowserScrollArgs
    risk: ToolRisk = "write"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(BrowserScrollArgs, args)
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(content="Browser worker is not configured.", is_error=True)
        return cast(ToolResult, await handler.browser_scroll(a.direction))


class BrowserScreenshotArgs(BaseModel):
    pass


class BrowserScreenshotTool(Tool):
    name = "browser_screenshot"
    description = "Capture a screenshot of the active browser session."
    args_model = BrowserScreenshotArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        _ = args
        handler = ctx.web_tools_handler
        if handler is None:
            return ToolResult(content="Browser worker is not configured.", is_error=True)
        return cast(ToolResult, await handler.browser_screenshot())
