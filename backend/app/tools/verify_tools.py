"""Phase 6 verification, patching, diagnosis, and background-process tools."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal, cast

from pydantic import BaseModel, Field

from app.sandbox.path_safety import normalize_workspace_relpath
from app.sandbox.process_manager import SandboxProcessManager, run_loopback_http_check
from app.tools.base import FileChangeRecord, Tool, ToolContext, ToolResult, ToolRisk
from app.verify.patcher import apply_unified_diff
from app.verify.profile import ProfileDetector


class ApplyPatchArgs(BaseModel):
    diff: str = Field(description="Unified diff text (--- a/... +++ b/...) to apply atomically.")
    allow_large_diff: bool = Field(
        default=False,
        description="Set true only if intentionally rewriting a large fraction of a file.",
    )


class ApplyPatchTool(Tool):
    name = "apply_patch"
    description = (
        "Atomically apply a unified diff across one or more workspace files (max +-2 line fuzz). "
        "Runs post-edit syntax checks and rejects diffs matching previously failed attempts."
    )
    args_model = ApplyPatchArgs
    risk: ToolRisk = "write"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(ApplyPatchArgs, args)
        norm_diff = "\n".join(line.rstrip() for line in a.diff.strip().splitlines())
        diff_hash = hashlib.sha256(norm_diff.encode("utf-8")).hexdigest()[:16]
        if diff_hash in ctx.failed_patch_hashes:
            return ToolResult(
                content=(
                    f"Patch rejected: normalized diff ({diff_hash}) matches a previously failed "
                    "attempt. Formulate a different fix."
                ),
                is_error=True,
            )

        res = apply_unified_diff(ctx.workspace_root, a.diff)
        if not res.applied:
            return ToolResult(content=res.error or "Patch failed.", is_error=True)

        if ctx.on_file_change is not None:
            for p in res.changed_files:
                await ctx.on_file_change(FileChangeRecord(path=p, kind="modify", diff_text=a.diff))

        msg = f"Applied patch to {len(res.changed_files)} file(s): {', '.join(res.changed_files)}."
        if res.syntax_warnings:
            msg += "\nWARNING (post-edit syntax check):\n" + "\n".join(res.syntax_warnings)
        return ToolResult(
            content=msg,
            metadata={"changed_files": res.changed_files, "diff_hash": diff_hash},
        )


class FormatFileArgs(BaseModel):
    path: str = Field(description="Workspace-relative file path to format.")


class FormatFileTool(Tool):
    name = "format_file"
    description = "Format a single workspace file using the project's configured formatter."
    args_model = FormatFileArgs
    risk: ToolRisk = "write"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(FormatFileArgs, args)
        try:
            rel = normalize_workspace_relpath(a.path)
        except Exception as exc:
            return ToolResult(content=str(exc), is_error=True)

        profile = ProfileDetector().detect(ctx.workspace_root)
        fmt_cmds = profile.commands.get("format", [])
        if fmt_cmds:
            base_cmd = fmt_cmds[0].command.replace("--check", "").rstrip(" .")
            cmd = f"{base_cmd} {rel}"
        elif rel.endswith(".py"):
            cmd = f"ruff format {rel}"
        else:
            return ToolResult(content=f"No formatter configured for '{rel}'.", is_error=True)
        exec_res = await ctx.sandbox.exec(cmd, timeout_s=30)
        if exec_res.exit_code != 0:
            err = exec_res.stderr or exec_res.stdout
            return ToolResult(
                content=f"Formatter failed ({exec_res.exit_code}): {err}",
                is_error=True,
            )
        return ToolResult(content=f"Formatted '{rel}'.")


class HypothesisInput(BaseModel):
    id: str
    statement: str
    evidence: str
    confidence: float = Field(ge=0.0, le=1.0)
    how_to_confirm: str


class SubmitDiagnosisArgs(BaseModel):
    symptoms: list[str]
    root_cause_hypotheses: list[HypothesisInput]
    chosen: str
    planned_change: str
    risk: Literal["low", "medium", "high"] = "low"


class SubmitDiagnosisTool(Tool):
    name = "submit_diagnosis"
    description = (
        "Submit a structured root-cause Diagnosis before making code edits during debugging. "
        "Required before patch tools are unlocked."
    )
    args_model = SubmitDiagnosisArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(SubmitDiagnosisArgs, args)
        if not a.root_cause_hypotheses:
            return ToolResult(content="At least one hypothesis is required.", is_error=True)
        if a.chosen not in {h.id for h in a.root_cause_hypotheses}:
            return ToolResult(
                content=f"Chosen hypothesis '{a.chosen}' must match one of the hypothesis ids.",
                is_error=True,
            )
        payload: dict[str, Any] = json.loads(a.model_dump_json())
        if ctx.on_submit_diagnosis is not None:
            err = await ctx.on_submit_diagnosis(payload)
            if err:
                return ToolResult(content=err, is_error=True)
        return ToolResult(
            content=f"Diagnosis recorded (chosen={a.chosen}, risk={a.risk}). Patching enabled."
        )


class StartProcessArgs(BaseModel):
    name: str
    command: str
    ready_pattern: str | None = None
    timeout_s: int = Field(default=15, ge=2, le=120)


class StartProcessTool(Tool):
    name = "start_process"
    description = "Start a bounded background process (e.g., web server) inside the workspace."
    args_model = StartProcessArgs
    risk: ToolRisk = "dangerous"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(StartProcessArgs, args)
        pm: SandboxProcessManager | None = ctx.process_manager
        if pm is None:
            return ToolResult(content="Process manager is not enabled.", is_error=True)
        ok, msg, port = await pm.start(
            name=a.name,
            command=a.command,
            ready_pattern=a.ready_pattern,
            timeout_s=a.timeout_s,
        )
        return ToolResult(content=msg, is_error=not ok, metadata={"port": port})


class ReadProcessLogsArgs(BaseModel):
    name: str
    tail: int = Field(default=50, ge=1, le=500)


class ReadProcessLogsTool(Tool):
    name = "read_process_logs"
    description = "Read recent stdout/stderr lines from a background process."
    args_model = ReadProcessLogsArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(ReadProcessLogsArgs, args)
        pm: SandboxProcessManager | None = ctx.process_manager
        if pm is None:
            return ToolResult(content="Process manager is not enabled.", is_error=True)
        ok, msg = pm.read_logs(a.name, tail=a.tail)
        return ToolResult(content=msg, is_error=not ok)


class StopProcessArgs(BaseModel):
    name: str


class StopProcessTool(Tool):
    name = "stop_process"
    description = "Stop a running background process by name."
    args_model = StopProcessArgs
    risk: ToolRisk = "write"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(StopProcessArgs, args)
        pm: SandboxProcessManager | None = ctx.process_manager
        if pm is None:
            return ToolResult(content="Process manager is not enabled.", is_error=True)
        ok, msg = await pm.stop(a.name)
        return ToolResult(content=msg, is_error=not ok)


class ListProcessesArgs(BaseModel):
    pass


class ListProcessesTool(Tool):
    name = "list_processes"
    description = "List active and recently stopped background processes for this task."
    args_model = ListProcessesArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        pm: SandboxProcessManager | None = ctx.process_manager
        if pm is None:
            return ToolResult(content="Process manager is not enabled.", is_error=True)
        return ToolResult(content=json.dumps(pm.list_processes(), indent=2))


class HttpCheckArgs(BaseModel):
    url: str = Field(description="Loopback URL (http://127.0.0.1:PORT/...) to smoke-check.")
    expect_status: int = Field(default=200, ge=100, le=599)


class HttpCheckTool(Tool):
    name = "http_check"
    description = "Smoke-test a local server running in the sandbox (loopback addresses only)."
    args_model = HttpCheckArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(HttpCheckArgs, args)
        ok, msg = await run_loopback_http_check(
            sandbox=ctx.sandbox, url=a.url, expect_status=a.expect_status
        )
        return ToolResult(content=msg, is_error=not ok)
