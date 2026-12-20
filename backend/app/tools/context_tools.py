"""Phase 7 context-engine tools: search_code, find_symbol, find_references, repo_map, outline."""

from __future__ import annotations

import json
from typing import Literal, cast

from pydantic import BaseModel, Field

from app.context.repomap import build_repo_map
from app.context.retrieval import RetrievalQuery, retrieve_code
from app.context.scanner import is_secret_file, redact_secrets
from app.context.store import IndexStore
from app.tools.base import Tool, ToolContext, ToolResult, ToolRisk


class SearchCodeArgs(BaseModel):
    query: str
    mode: Literal["auto", "lexical", "semantic", "symbol"] = "auto"
    paths: list[str] | None = None
    k: int = Field(default=8, ge=1, le=25)


class SearchCodeTool(Tool):
    name = "search_code"
    description = (
        "Hybrid code search (symbol + lexical + semantic). Returns file paths, line ranges, "
        "short excerpts, and match reasons. Prefer this over blind grep."
    )
    args_model = SearchCodeArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(SearchCodeArgs, args)
        store: IndexStore | None = ctx.index_store
        if store is None:
            return ToolResult(
                content=json.dumps(
                    {"index_unavailable": True, "guidance": "Use `grep` to search the workspace."}
                )
            )
        hits = await retrieve_code(
            query=RetrievalQuery(text=a.query, k=a.k, mode=a.mode, paths=a.paths),
            store=store,
        )
        if not hits:
            return ToolResult(content="No matching code spans found.")
        lines = []
        for h in hits:
            lines.append(
                f"{h.path}:{h.start_line}-{h.end_line} "
                f"(score={h.score}, reason={h.reason})\n{h.text[:600]}"
            )
        return ToolResult(content="\n---\n".join(lines))


class FindSymbolArgs(BaseModel):
    name: str
    kind: str | None = None


class FindSymbolTool(Tool):
    name = "find_symbol"
    description = (
        "Find symbol definitions (classes, functions, methods, interfaces) by exact or prefix name."
    )
    args_model = FindSymbolArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(FindSymbolArgs, args)
        store: IndexStore | None = ctx.index_store
        if store is None:
            return ToolResult(
                content=json.dumps({"index_unavailable": True, "guidance": "Use `grep`."})
            )
        syms = store.find_symbols(a.name, kind=a.kind)
        if not syms:
            return ToolResult(content=f"No symbols matching '{a.name}'.")
        return ToolResult(
            content="\n".join(
                f"{s.file}:{s.start_line}-{s.end_line} [{s.kind}] "
                f"{s.qualified_name} :: {s.signature}"
                for s in syms
            )
        )


class FindReferencesArgs(BaseModel):
    symbol_or_name: str


class FindReferencesTool(Tool):
    name = "find_references"
    description = "Find best-effort callers, imports, and references to a symbol name."
    args_model = FindReferencesArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(FindReferencesArgs, args)
        store: IndexStore | None = ctx.index_store
        if store is None:
            return ToolResult(
                content=json.dumps({"index_unavailable": True, "guidance": "Use `grep`."})
            )
        name = a.symbol_or_name.split(".")[-1]
        refs = store.find_references(name)
        if not refs:
            return ToolResult(content=f"No references found for '{name}'.")
        return ToolResult(
            content="\n".join(
                f"{r.from_file}:{r.line} [{r.kind}] -> {r.to_name} "
                f"(resolved={r.to_symbol_id is not None})"
                for r in refs
            )
        )


class RepoMapArgs(BaseModel):
    focus: list[str] | None = None
    budget_tokens: int = Field(default=1500, ge=100, le=6000)


class RepoMapTool(Tool):
    name = "repo_map"
    description = "Generate a ranked, signature-only repository map fitted to a token budget."
    args_model = RepoMapArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(RepoMapArgs, args)
        text = build_repo_map(
            workspace_root=ctx.workspace_root,
            store=ctx.index_store,
            focus_files=a.focus,
            budget_tokens=a.budget_tokens,
        )
        return ToolResult(content=text)


class OutlineArgs(BaseModel):
    path: str


class OutlineTool(Tool):
    name = "outline"
    description = (
        "List symbols and line ranges in a single file (cheaper than reading the full file)."
    )
    args_model = OutlineArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(OutlineArgs, args)
        if is_secret_file(a.path):
            return ToolResult(content="Access denied for secret file.", is_error=True)
        store: IndexStore | None = ctx.index_store
        if store is None:
            return ToolResult(
                content=json.dumps(
                    {"index_unavailable": True, "guidance": "Use `read_file` with line ranges."}
                )
            )
        syms = store.get_file_symbols(a.path)
        if not syms:
            return ToolResult(content=f"No indexed symbols for '{a.path}'.")
        return ToolResult(
            content="\n".join(
                f"L{s.start_line}-{s.end_line} [{s.kind}] {s.signature}" for s in syms
            )
        )


class RecallResultArgs(BaseModel):
    id: str


class RecallResultTool(Tool):
    name = "recall_result"
    description = "Retrieve the full text of a masked earlier tool result by its id."
    args_model = RecallResultArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(RecallResultArgs, args)
        raw = ctx.recall_store.get(a.id)
        if raw is None:
            return ToolResult(content=f"Result id '{a.id}' not found.", is_error=True)
        return ToolResult(content=raw)


class PinContextArgs(BaseModel):
    path: str
    start_line: int | None = None
    end_line: int | None = None


class PinContextTool(Tool):
    name = "pin_context"
    description = "Pin a file or line range so it stays in prompt context."
    args_model = PinContextArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(PinContextArgs, args)
        if is_secret_file(a.path):
            return ToolResult(content="Cannot pin secret file.", is_error=True)
        if ctx.on_pin_context is not None:
            await ctx.on_pin_context(a.path, a.start_line, a.end_line)
        return ToolResult(content=f"Pinned {a.path} ({a.start_line or 1}-{a.end_line or 'EOF'}).")


class RememberArgs(BaseModel):
    fact: str
    kind: Literal["convention", "decision", "known_issue", "user_preference"] = "decision"


class RememberTool(Tool):
    name = "remember"
    description = "Propose a durable project memory entry (convention, decision, or preference)."
    args_model = RememberArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(RememberArgs, args)
        clean = redact_secrets(a.fact)
        if "[REDACTED_SECRET]" in clean:
            return ToolResult(
                content="Rejected: memory entries must not contain secrets.", is_error=True
            )
        if ctx.on_remember is not None:
            err = await ctx.on_remember(clean, a.kind)
            if err:
                return ToolResult(content=err, is_error=True)
        return ToolResult(content=f"Proposed memory ({a.kind}): {clean}")
