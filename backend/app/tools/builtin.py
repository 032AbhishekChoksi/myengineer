"""Built-in Phase 2 workspace and execution tools."""

from __future__ import annotations

import difflib
import fnmatch
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import anyio
from pydantic import BaseModel, Field

from app.errors import PathTraversalError
from app.sandbox.output_cap import truncate_text_head_tail
from app.sandbox.path_safety import normalize_workspace_relpath, resolve_workspace_path
from app.tools.base import FileChangeRecord, Tool, ToolContext, ToolResult, ToolRisk

_SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)
_MAX_LIST_ENTRIES = 200
_MAX_READ_CHARS = 32_000
_MAX_READ_LINES = 400
_MAX_GREP_MATCHES = 100


def _unified_diff(path: str, before: str, after: str) -> str:
    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
    )
    return "".join(lines)


def _is_binary(data: bytes) -> bool:
    if b"\x00" in data[:8192]:
        return True
    try:
        data[:8192].decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


# ---------------------------------------------------------------------------
# list_dir
# ---------------------------------------------------------------------------


class ListDirArgs(BaseModel):
    path: str = Field(default=".", description="Workspace-relative directory path (default '.')")
    depth: int = Field(default=2, ge=1, le=6, description="Maximum traversal depth (1..6)")


class ListDirTool(Tool):
    name = "list_dir"
    description = (
        "List files and directories inside the workspace as a tree, skipping .git, "
        'node_modules, __pycache__, and virtual environments. Example: {"path": ".", "depth": 2}.'
    )
    args_model = ListDirArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(ListDirArgs, args)
        try:
            target = resolve_workspace_path(ctx.workspace_root, a.path)
        except PathTraversalError as exc:
            return ToolResult(content=str(exc), is_error=True)

        if not target.exists():
            return ToolResult(content=f"Directory not found: {a.path}", is_error=True)
        if not target.is_dir():
            return ToolResult(content=f"Not a directory: {a.path}", is_error=True)

        def _walk() -> tuple[list[str], bool]:
            entries: list[str] = []
            truncated = False

            def _visit(cur: Path, prefix: str, level: int) -> None:
                nonlocal truncated
                if level > a.depth or truncated:
                    return
                try:
                    children = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
                except OSError:
                    return
                for child in children:
                    if child.name in _SKIP_DIRS:
                        continue
                    if len(entries) >= _MAX_LIST_ENTRIES:
                        truncated = True
                        return
                    is_dir = child.is_dir()
                    entries.append(f"{prefix}{child.name}{'/' if is_dir else ''}")
                    if is_dir and level < a.depth:
                        _visit(child, f"{prefix}  ", level + 1)

            _visit(target, "", 1)
            return entries, truncated

        entries, truncated = await anyio.to_thread.run_sync(_walk)
        if not entries:
            return ToolResult(content="(empty directory)")
        body = "\n".join(entries)
        if truncated:
            body += f"\n... [truncated at {_MAX_LIST_ENTRIES} entries; narrow 'path' or 'depth']"
        return ToolResult(
            content=body, metadata={"entry_count": len(entries), "truncated": truncated}
        )


# ---------------------------------------------------------------------------
# read_file
# ---------------------------------------------------------------------------


class ReadFileArgs(BaseModel):
    path: str = Field(description="Workspace-relative file path to read")
    start_line: int | None = Field(default=None, ge=1, description="1-indexed start line")
    end_line: int | None = Field(default=None, ge=1, description="1-indexed inclusive end line")


class ReadFileTool(Tool):
    name = "read_file"
    description = (
        "Read a text file with 1-indexed line numbers. Use start_line and end_line for large "
        'files. Example: {"path": "src/main.py", "start_line": 1, "end_line": 80}.'
    )
    args_model = ReadFileArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(ReadFileArgs, args)
        try:
            raw = await ctx.sandbox.read_file(a.path)
        except PathTraversalError as exc:
            return ToolResult(content=str(exc), is_error=True)
        except FileNotFoundError:
            return ToolResult(content=f"File not found: {a.path}", is_error=True)
        except OSError as exc:
            return ToolResult(content=f"Failed to read {a.path}: {exc}", is_error=True)

        if _is_binary(raw):
            return ToolResult(
                content=f"Refused to read binary file: {a.path}",
                is_error=True,
            )

        text = raw.decode("utf-8")
        lines = text.splitlines()
        total_lines = len(lines)
        start = a.start_line or 1
        end = a.end_line if a.end_line is not None else total_lines

        if start > total_lines and total_lines > 0:
            return ToolResult(
                content=f"start_line {start} exceeds file length ({total_lines} lines).",
                is_error=True,
            )
        if end < start:
            return ToolResult(
                content=f"end_line ({end}) must be >= start_line ({start}).",
                is_error=True,
            )

        truncated = False
        if end - start + 1 > _MAX_READ_LINES:
            end = start + _MAX_READ_LINES - 1
            truncated = True

        selected = lines[start - 1 : end]
        numbered = "\n".join(f"{start + i}: {line}" for i, line in enumerate(selected))
        if len(numbered) > _MAX_READ_CHARS:
            numbered, _ = truncate_text_head_tail(numbered, _MAX_READ_CHARS)
            truncated = True

        if truncated:
            numbered += (
                f"\n... [truncated; file has {total_lines} lines. "
                "Use start_line/end_line ranges to read specific sections]"
            )
        return ToolResult(
            content=numbered if numbered else "(empty file)",
            metadata={"total_lines": total_lines, "truncated": truncated},
        )


# ---------------------------------------------------------------------------
# write_file
# ---------------------------------------------------------------------------


class WriteFileArgs(BaseModel):
    path: str = Field(description="Workspace-relative file path to write")
    content: str = Field(description="Full text content to write to the file")
    overwrite: bool = Field(
        default=False,
        description="Must be true to overwrite an existing file",
    )


class WriteFileTool(Tool):
    name = "write_file"
    description = (
        "Create a new file or overwrite an existing file (requires overwrite=true if it exists). "
        "Creates parent directories automatically. Prefer edit_file for modifying existing files."
    )
    args_model = WriteFileArgs
    risk: ToolRisk = "write"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(WriteFileArgs, args)
        try:
            rel = normalize_workspace_relpath(a.path)
            target = resolve_workspace_path(ctx.workspace_root, rel)
        except PathTraversalError as exc:
            return ToolResult(content=str(exc), is_error=True)

        before_text = ""
        existed = target.exists()
        if existed:
            if not target.is_file():
                return ToolResult(content=f"Path exists and is not a file: {rel}", is_error=True)
            if not a.overwrite:
                return ToolResult(
                    content=(
                        f"File '{rel}' already exists. Pass overwrite=true to replace it, "
                        "or use edit_file for targeted changes."
                    ),
                    is_error=True,
                )
            raw_before = await ctx.sandbox.read_file(rel)
            if not _is_binary(raw_before):
                before_text = raw_before.decode("utf-8")

        await ctx.sandbox.write_file(rel, a.content.encode("utf-8"))
        kind = "modify" if existed else "create"
        diff = _unified_diff(rel, before_text, a.content)
        if ctx.on_file_change is not None:
            await ctx.on_file_change(FileChangeRecord(path=rel, kind=kind, diff_text=diff))

        return ToolResult(
            content=f"{'Updated' if existed else 'Created'} {rel} ({len(a.content)} bytes).",
            metadata={"path": rel, "kind": kind},
        )


# ---------------------------------------------------------------------------
# edit_file
# ---------------------------------------------------------------------------


class EditFileArgs(BaseModel):
    path: str = Field(description="Workspace-relative file path to edit")
    old_str: str = Field(description="Exact existing text to replace")
    new_str: str = Field(description="Replacement text")
    replace_all: bool = Field(
        default=False,
        description="If true, replace all occurrences; otherwise require exactly one match",
    )


class EditFileTool(Tool):
    name = "edit_file"
    description = (
        "Replace an exact string in an existing file. Fails if old_str is not found or matches "
        "multiple locations (unless replace_all=true). Always read_file before editing."
    )
    args_model = EditFileArgs
    risk: ToolRisk = "write"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(EditFileArgs, args)
        if not a.old_str:
            return ToolResult(content="old_str cannot be empty.", is_error=True)

        try:
            rel = normalize_workspace_relpath(a.path)
            raw = await ctx.sandbox.read_file(rel)
        except PathTraversalError as exc:
            return ToolResult(content=str(exc), is_error=True)
        except FileNotFoundError:
            return ToolResult(content=f"File not found: {a.path}", is_error=True)

        if _is_binary(raw):
            return ToolResult(content=f"Cannot edit binary file: {rel}", is_error=True)

        text = raw.decode("utf-8")
        count = text.count(a.old_str)
        if count == 0:
            return ToolResult(
                content=(
                    f"old_str not found in '{rel}' ({len(text.splitlines())} lines). "
                    "Read the file and verify exact whitespace and indentation."
                ),
                is_error=True,
            )

        if count > 1 and not a.replace_all:
            # Report match line numbers and nearby context to help the model disambiguate
            contexts: list[str] = []
            lines = text.splitlines()
            start_idx = 0
            for _ in range(min(count, 5)):
                pos = text.find(a.old_str, start_idx)
                if pos == -1:
                    break
                line_no = text[:pos].count("\n") + 1
                snippet_start = max(0, line_no - 2)
                snippet_end = min(len(lines), line_no + 2)
                snippet = " | ".join(
                    f"L{i + 1}: {lines[i][:80]}" for i in range(snippet_start, snippet_end)
                )
                contexts.append(f"line {line_no} ({snippet})")
                start_idx = pos + len(a.old_str)
            return ToolResult(
                content=(
                    f"Ambiguous edit in '{rel}': old_str matched {count} times "
                    f"({'; '.join(contexts)}). Include more context or set replace_all=true."
                ),
                is_error=True,
            )

        updated = (
            text.replace(a.old_str, a.new_str)
            if a.replace_all
            else text.replace(a.old_str, a.new_str, 1)
        )
        await ctx.sandbox.write_file(rel, updated.encode("utf-8"))
        diff = _unified_diff(rel, text, updated)
        if ctx.on_file_change is not None:
            await ctx.on_file_change(FileChangeRecord(path=rel, kind="modify", diff_text=diff))

        replaced = count if a.replace_all else 1
        msg = f"Edited '{rel}' ({replaced} replacement{'s' if replaced != 1 else ''})."
        from app.verify.patcher import check_syntax

        syn = check_syntax(rel, updated)
        if syn:
            msg += f"\nWARNING (post-edit syntax check): {syn}"
        return ToolResult(
            content=msg,
            metadata={"path": rel, "replacements": replaced, "syntax_warning": syn},
        )


# ---------------------------------------------------------------------------
# delete_path
# ---------------------------------------------------------------------------


class DeletePathArgs(BaseModel):
    path: str = Field(description="Workspace-relative file or directory path to delete")


class DeletePathTool(Tool):
    name = "delete_path"
    description = "Delete a file or directory inside the workspace. Requires user approval."
    args_model = DeletePathArgs
    risk: ToolRisk = "dangerous"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(DeletePathArgs, args)
        try:
            rel = normalize_workspace_relpath(a.path)
            if rel == ".":
                return ToolResult(content="Cannot delete the workspace root.", is_error=True)
            target = resolve_workspace_path(ctx.workspace_root, rel)
        except PathTraversalError as exc:
            return ToolResult(content=str(exc), is_error=True)

        if not target.exists() and not target.is_symlink():
            return ToolResult(content=f"Path not found: {rel}", is_error=True)

        before_text = ""
        if target.is_file():
            raw = await anyio.to_thread.run_sync(target.read_bytes)
            if not _is_binary(raw):
                before_text = raw.decode("utf-8")
            await anyio.to_thread.run_sync(target.unlink)
        else:
            await anyio.to_thread.run_sync(shutil.rmtree, target)

        diff = _unified_diff(rel, before_text, "") if before_text else ""
        if ctx.on_file_change is not None:
            await ctx.on_file_change(FileChangeRecord(path=rel, kind="delete", diff_text=diff))

        return ToolResult(content=f"Deleted '{rel}'.", metadata={"path": rel})


# ---------------------------------------------------------------------------
# grep
# ---------------------------------------------------------------------------


class GrepArgs(BaseModel):
    pattern: str = Field(description="Regular expression or text pattern to search for")
    path: str = Field(default=".", description="Workspace-relative file or directory to search")
    glob: str | None = Field(
        default=None, description="Optional filename glob filter (e.g. '*.py')"
    )


class GrepTool(Tool):
    name = "grep"
    description = (
        "Search workspace files for a regex pattern using ripgrep. "
        'Example: {"pattern": "def main", "path": "src", "glob": "*.py"}.'
    )
    args_model = GrepArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(GrepArgs, args)
        try:
            rel = normalize_workspace_relpath(a.path)
            target = resolve_workspace_path(ctx.workspace_root, rel)
        except PathTraversalError as exc:
            return ToolResult(content=str(exc), is_error=True)

        if not target.exists():
            return ToolResult(content=f"Path not found: {a.path}", is_error=True)

        # Try ripgrep in sandbox first; if unavailable, fall back to Python
        cmd_parts = ["rg", "--line-number", "--no-heading", "--color", "never"]
        for skip in (".git", "node_modules", "__pycache__", ".venv", "venv"):
            cmd_parts.extend(["--glob", f"!{skip}/**"])
        if a.glob:
            cmd_parts.extend(["--glob", a.glob])
        cmd_parts.extend(["--", a.pattern, rel])
        cmd = (
            subprocess.list2cmdline(cmd_parts)
            if sys.platform == "win32"
            else " ".join(shlex.quote(p) for p in cmd_parts)
        )

        res = await ctx.sandbox.exec(cmd, timeout_s=30)
        if res.exit_code != 0 and (
            "not found" in res.stderr.lower() or "not recognized" in res.stderr.lower()
        ):
            return await anyio.to_thread.run_sync(self._python_grep, ctx.workspace_root, target, a)
        if res.exit_code == 0:
            lines = res.stdout.splitlines()
            truncated = len(lines) > _MAX_GREP_MATCHES
            out = "\n".join(lines[:_MAX_GREP_MATCHES])
            if truncated:
                out += f"\n... [truncated at {_MAX_GREP_MATCHES} matches]"
            return ToolResult(content=out or "(no matches)")
        if res.exit_code == 1:
            return ToolResult(content="(no matches)")

        return ToolResult(
            content=f"grep failed (exit {res.exit_code}): {res.stderr.strip()}",
            is_error=True,
        )

    @staticmethod
    def _python_grep(root: Path, target: Path, a: GrepArgs) -> ToolResult:
        try:
            regex = re.compile(a.pattern)
        except re.error as exc:
            return ToolResult(content=f"Invalid regex pattern: {exc}", is_error=True)

        matches: list[str] = []
        files = [target] if target.is_file() else list(target.rglob("*"))
        for file_path in files:
            if not file_path.is_file():
                continue
            if any(part in _SKIP_DIRS for part in file_path.parts):
                continue
            if a.glob and not fnmatch.fnmatch(file_path.name, a.glob):
                continue
            try:
                raw = file_path.read_bytes()
            except OSError:
                continue
            if _is_binary(raw):
                continue
            rel_str = file_path.resolve().relative_to(root.resolve()).as_posix()
            for idx, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
                if regex.search(line):
                    matches.append(f"{rel_str}:{idx}:{line}")
                    if len(matches) >= _MAX_GREP_MATCHES:
                        return ToolResult(
                            content="\n".join(matches)
                            + f"\n... [truncated at {_MAX_GREP_MATCHES} matches]"
                        )
        return ToolResult(content="\n".join(matches) if matches else "(no matches)")


# ---------------------------------------------------------------------------
# run_command
# ---------------------------------------------------------------------------


class RunCommandArgs(BaseModel):
    command: str = Field(description="Non-interactive shell command to run inside /workspace")
    timeout_s: int = Field(
        default=60,
        ge=1,
        le=300,
        description="Wall-clock timeout in seconds (1..300)",
    )


class RunCommandTool(Tool):
    name = "run_command"
    description = (
        "Execute a non-interactive shell command inside the sandbox (/workspace). "
        "Keep commands non-interactive (e.g. pytest, python script.py, npm test)."
    )
    args_model = RunCommandArgs
    risk: ToolRisk = "dangerous"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(RunCommandArgs, args)
        result = await ctx.sandbox.exec(
            a.command,
            cwd="/workspace",
            timeout_s=a.timeout_s,
            on_output=ctx.emit_output,
        )
        parts = [f"exit_code: {result.exit_code} (duration: {result.duration_ms} ms)"]
        if result.timed_out:
            parts.append(f"[TIMED OUT after {a.timeout_s}s]")
        if result.truncated:
            parts.append("[OUTPUT TRUNCATED]")
        if result.stdout:
            parts.append(f"--- stdout ---\n{result.stdout.rstrip()}")
        if result.stderr:
            parts.append(f"--- stderr ---\n{result.stderr.rstrip()}")

        output_text = "\n".join(parts)
        output_text, _ = truncate_text_head_tail(output_text, _MAX_READ_CHARS)
        is_err = result.exit_code != 0 or result.timed_out
        return ToolResult(
            content=output_text,
            is_error=is_err,
            metadata={
                "exit_code": result.exit_code,
                "duration_ms": result.duration_ms,
                "timed_out": result.timed_out,
                "truncated": result.truncated,
            },
        )


# ---------------------------------------------------------------------------
# finish
# ---------------------------------------------------------------------------


class FinishArgs(BaseModel):
    summary: str = Field(description="Clear, concise summary of what was accomplished and verified")


class FinishTool(Tool):
    name = "finish"
    description = "Signal task completion and present the final summary to the user."
    args_model = FinishArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(FinishArgs, args)
        return ToolResult(content=a.summary, metadata={"finished": True})
