"""ToolRegistry for tool lookup, allow-lists, and ToolSpec export."""

from __future__ import annotations

from collections.abc import Iterable

from app.llm.types import ToolSpec
from app.tools.base import Tool


class ToolRegistry:
    """Registry of available agent tools with per-task allow-list filtering."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """Register a tool instance by its unique name."""
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        """Look up a tool by name."""
        return self._tools.get(name)

    def list_tools(self, allowlist: Iterable[str] | None = None) -> list[Tool]:
        """Return registered tools, optionally filtered by an allow-list."""
        if allowlist is None:
            return list(self._tools.values())
        allowed = set(allowlist)
        return [t for t in self._tools.values() if t.name in allowed]

    def to_specs(self, allowlist: Iterable[str] | None = None) -> list[ToolSpec]:
        """Export ToolSpecs for the LLM gateway."""
        return [t.to_spec() for t in self.list_tools(allowlist)]


def create_default_registry() -> ToolRegistry:
    """Create a ToolRegistry pre-populated with all built-in Phase 2 tools."""
    from app.tools.builtin import (
        DeletePathTool,
        EditFileTool,
        FinishTool,
        GrepTool,
        ListDirTool,
        ReadFileTool,
        RunCommandTool,
        WriteFileTool,
    )
    from app.tools.context_tools import (
        FindReferencesTool,
        FindSymbolTool,
        OutlineTool,
        PinContextTool,
        RecallResultTool,
        RememberTool,
        RepoMapTool,
        SearchCodeTool,
    )
    from app.tools.plan_tools import AskUserTool, CompleteStepTool, ProposePlanChangeTool
    from app.tools.verify_tools import (
        ApplyPatchTool,
        FormatFileTool,
        HttpCheckTool,
        ListProcessesTool,
        ReadProcessLogsTool,
        StartProcessTool,
        StopProcessTool,
        SubmitDiagnosisTool,
    )
    from app.tools.web_tools import (
        BrowserClickTool,
        BrowserOpenTool,
        BrowserScreenshotTool,
        BrowserScrollTool,
        BrowserTypeTool,
        OpenPageTool,
        ReadPageTool,
        ResearchTool,
        WebSearchTool,
    )

    registry = ToolRegistry()
    for tool in (
        ListDirTool(),
        ReadFileTool(),
        WriteFileTool(),
        EditFileTool(),
        DeletePathTool(),
        GrepTool(),
        RunCommandTool(),
        FinishTool(),
        CompleteStepTool(),
        ProposePlanChangeTool(),
        AskUserTool(),
        WebSearchTool(),
        OpenPageTool(),
        ReadPageTool(),
        ResearchTool(),
        BrowserOpenTool(),
        BrowserClickTool(),
        BrowserTypeTool(),
        BrowserScrollTool(),
        BrowserScreenshotTool(),
        ApplyPatchTool(),
        FormatFileTool(),
        SubmitDiagnosisTool(),
        StartProcessTool(),
        ReadProcessLogsTool(),
        StopProcessTool(),
        ListProcessesTool(),
        HttpCheckTool(),
        SearchCodeTool(),
        FindSymbolTool(),
        FindReferencesTool(),
        RepoMapTool(),
        OutlineTool(),
        RecallResultTool(),
        PinContextTool(),
        RememberTool(),
    ):
        registry.register(tool)
    return registry
