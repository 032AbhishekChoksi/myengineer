"""Single-agent ReAct tool-calling loop with budgets, approvals, stagnation, and snapshots."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import structlog
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.budget import BudgetTracker, TaskBudgets
from app.core.context import assemble_context, build_compact_tree, render_system_prompt
from app.core.events import (
    ApprovalRequestedEvent,
    ApprovalResolvedEvent,
    AssistantMessageEvent,
    BudgetWarningEvent,
    ErrorEvent,
    EventBus,
    FileChangedEvent,
    TaskFinishedEvent,
    TaskStartedEvent,
    ThoughtDeltaEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
    ToolOutputDeltaEvent,
    UsageUpdateEvent,
)
from app.core.snapshots import commit_step_snapshot, ensure_git_repo
from app.db.models import Approval, ApprovalStatus, FileChange, Task, TaskStatus, utcnow
from app.llm.gateway import LLMGateway
from app.llm.types import (
    ChatMessage,
    LLMError,
    LLMRequest,
    LLMRequestMetadata,
    TokenUsage,
    ToolCall,
    ToolCallPart,
    ToolResultMessage,
)
from app.sandbox.base import Sandbox, Stream
from app.sandbox.policies import CommandPolicy
from app.tools.base import FileChangeRecord, ToolContext, ToolResult
from app.tools.registry import ToolRegistry

logger = structlog.get_logger("app.core.agent_loop")

ApprovalWaiter = Callable[
    [Approval], Awaitable[tuple[Literal["approved", "denied", "expired"], str | None]]
]


@dataclass
class LoopOutcome:
    """Result returned by run_agent_loop (used by Orchestrator in step_mode)."""

    status: Literal["completed", "failed", "cancelled", "replan_requested"]
    summary: str | None = None
    error: str | None = None
    changed_files: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    steps: int = 0
    plan_change_reason: str | None = None
    plan_change_suggestion: str | None = None


async def run_agent_loop(
    *,
    task_id: uuid.UUID,
    project_id: uuid.UUID,
    goal: str,
    model: str,
    workspace_root: Path,
    session_factory: async_sessionmaker[AsyncSession],
    gateway: LLMGateway,
    sandbox: Sandbox,
    registry: ToolRegistry,
    event_bus: EventBus,
    policy: CommandPolicy,
    budgets: TaskBudgets,
    cancel_event: asyncio.Event,
    wait_for_approval: ApprovalWaiter,
    history_messages: list[ChatMessage] | None = None,
    context_window: int = 128_000,
    tool_allowlist: list[str] | None = None,
    step_mode: bool = False,
    extra_system_context: str | None = None,
    requires_verification: bool = False,
    on_ask_user: Callable[[str, list[str]], Awaitable[str]] | None = None,
    on_propose_plan_change: Callable[[str, str], Awaitable[None]] | None = None,
    research_runner: Callable[[str, str], Awaitable[str]] | None = None,
    web_tools_handler: Any = None,
    process_manager: Any = None,
    require_diagnosis_before_patch: bool = False,
    on_submit_diagnosis: Callable[[dict[str, Any]], Awaitable[str | None]] | None = None,
    failed_patch_hashes: set[str] | None = None,
) -> LoopOutcome:
    """Execute the bounded single-agent tool-calling loop for a task or plan step."""
    log = logger.bind(task_id=str(task_id), project_id=str(project_id))
    tracker = BudgetTracker(budgets)
    system_prompt = render_system_prompt(workspace_path="/workspace")
    if extra_system_context:
        system_prompt = f"{system_prompt}\n\n{extra_system_context}"
    task_messages: list[ChatMessage | ToolResultMessage] = []
    tool_specs = registry.to_specs(tool_allowlist)

    recent_signatures: list[str] = []
    stagnation_warnings = 0
    verified_actions: list[str] = []
    all_changed_files: list[str] = []
    replan_request: tuple[str, str] | None = None
    diagnosis_submitted = False

    async def _update_task(**fields: Any) -> None:
        if step_mode:
            return
        async with session_factory() as session:
            row = await session.get(Task, task_id)
            if row is None:
                return
            for k, v in fields.items():
                setattr(row, k, v)
            session.add(row)
            await session.commit()

    async def _finish(
        status: TaskStatus,
        *,
        summary: str | None = None,
        error: str | None = None,
    ) -> LoopOutcome:
        if not step_mode:
            await _update_task(
                status=status.value,
                ended_at=utcnow(),
                step_count=tracker.steps,
                input_tokens=tracker.input_tokens,
                output_tokens=tracker.output_tokens,
                cost_usd=tracker.cost_usd,
                final_summary=summary,
                error=error,
            )
            await event_bus.emit(
                task_id,
                TaskFinishedEvent(
                    status=status.value,
                    summary=summary,
                    error=error,
                    step_count=tracker.steps,
                    input_tokens=tracker.input_tokens,
                    output_tokens=tracker.output_tokens,
                    cost_usd=tracker.cost_usd,
                ),
            )
            event_bus.emit_project_event(
                project_id,
                "task_status_changed",
                {"task_id": str(task_id), "status": status.value},
            )
        mapped: Literal["completed", "failed", "cancelled", "replan_requested"] = (
            "cancelled"
            if status == TaskStatus.CANCELLED
            else ("failed" if status == TaskStatus.FAILED else "completed")
        )
        return LoopOutcome(
            status=mapped,
            summary=summary,
            error=error,
            changed_files=all_changed_files,
            input_tokens=tracker.input_tokens,
            output_tokens=tracker.output_tokens,
            cost_usd=tracker.cost_usd,
            steps=tracker.steps,
        )

    if not step_mode:
        await _update_task(status=TaskStatus.RUNNING.value, started_at=utcnow())
        await sandbox.start()
        await ensure_git_repo(workspace_root)
        await event_bus.emit(
            task_id,
            TaskStartedEvent(project_id=str(project_id), goal=goal, model=model),
        )
        event_bus.emit_project_event(
            project_id,
            "task_status_changed",
            {"task_id": str(task_id), "status": TaskStatus.RUNNING.value},
        )

    try:
        while True:
            if cancel_event.is_set():
                return await _finish(TaskStatus.CANCELLED, error="Task cancelled by user")

            budget_res = tracker.check()
            if budget_res.exceeded:
                await event_bus.emit(
                    task_id,
                    ErrorEvent(
                        code="budget_exceeded",
                        message=budget_res.reason or "Budget exceeded",
                        step=tracker.steps,
                    ),
                )
                return await _finish(TaskStatus.FAILED, error=budget_res.reason)
            if budget_res.warning:
                await event_bus.emit(
                    task_id,
                    BudgetWarningEvent(
                        metric=budget_res.metric or "max_steps",
                        current=budget_res.current,
                        limit=budget_res.limit,
                        message=budget_res.warning,
                    ),
                )

            tracker.steps += 1
            step = tracker.steps
            tree = build_compact_tree(workspace_root)
            prompt_messages = assemble_context(
                system_prompt=system_prompt,
                goal=goal,
                workspace_tree=tree,
                history_messages=history_messages or [],
                task_messages=task_messages,
                context_window=context_window,
                model=model,
            )

            req = LLMRequest(
                model=model,
                messages=prompt_messages,
                tools=tool_specs if tool_specs else None,
                tool_choice="auto" if tool_specs else None,
                metadata=LLMRequestMetadata(project_id=project_id, purpose="agent_step"),
            )

            # Stream LLM response
            text_chunks: list[str] = []
            tool_calls: list[ToolCall] = []
            step_usage: TokenUsage | None = None

            try:
                async for chunk in gateway.stream(req):
                    if cancel_event.is_set():
                        return await _finish(TaskStatus.CANCELLED, error="Task cancelled by user")
                    if chunk.delta:
                        text_chunks.append(chunk.delta)
                        await event_bus.emit(
                            task_id, ThoughtDeltaEvent(step=step, delta=chunk.delta)
                        )
                    if chunk.tool_calls:
                        tool_calls = list(chunk.tool_calls)
                    if chunk.usage is not None:
                        step_usage = chunk.usage
            except asyncio.CancelledError:
                return await _finish(TaskStatus.CANCELLED, error="Task cancelled by user")
            except LLMError as exc:
                await event_bus.emit(
                    task_id,
                    ErrorEvent(code=exc.code, message=exc.message, step=step),
                )
                return await _finish(TaskStatus.FAILED, error=exc.message)

            if step_usage is not None:
                tracker.record_usage(
                    step_usage.input_tokens,
                    step_usage.output_tokens,
                    step_usage.cost_usd or 0.0,
                )
                await event_bus.emit(
                    task_id,
                    UsageUpdateEvent(
                        step=step,
                        input_tokens=step_usage.input_tokens,
                        output_tokens=step_usage.output_tokens,
                        total_input_tokens=tracker.input_tokens,
                        total_output_tokens=tracker.output_tokens,
                        cost_usd=tracker.cost_usd,
                    ),
                )

            assistant_text = "".join(text_chunks).strip()
            if assistant_text:
                await event_bus.emit(
                    task_id, AssistantMessageEvent(step=step, content=assistant_text)
                )

            # No tool calls => final answer
            if not tool_calls:
                return await _finish(TaskStatus.COMPLETED, summary=assistant_text)

            # Record assistant turn with tool calls in task_messages
            assistant_parts: list[Any] = []
            if assistant_text:
                from app.llm.types import TextPart

                assistant_parts.append(TextPart(text=assistant_text))
            for tc in tool_calls:
                assistant_parts.append(ToolCallPart(id=tc.id, name=tc.name, arguments=tc.arguments))
            task_messages.append(ChatMessage(role="assistant", content=assistant_parts))

            step_changed_files: list[FileChangeRecord] = []
            step_had_success = False
            finished_summary: str | None = None

            for tc in tool_calls:
                if cancel_event.is_set():
                    return await _finish(TaskStatus.CANCELLED, error="Task cancelled by user")

                tool = registry.get(tc.name)
                if tool is None:
                    err_msg = f"Unknown tool '{tc.name}'."
                    await event_bus.emit(
                        task_id,
                        ToolCallStartedEvent(
                            step=step, tool_call_id=tc.id, tool_name=tc.name, args=tc.arguments
                        ),
                    )
                    await event_bus.emit(
                        task_id,
                        ToolCallFinishedEvent(
                            step=step,
                            tool_call_id=tc.id,
                            tool_name=tc.name,
                            is_error=True,
                            content_preview=err_msg,
                        ),
                    )
                    task_messages.append(
                        ToolResultMessage(tool_call_id=tc.id, content=err_msg, is_error=True)
                    )
                    tracker.consecutive_errors += 1
                    continue

                if tc.parse_error is not None:
                    err_msg = f"Malformed tool arguments for '{tc.name}': {tc.parse_error}"
                    await event_bus.emit(
                        task_id,
                        ToolCallStartedEvent(
                            step=step, tool_call_id=tc.id, tool_name=tc.name, args={}
                        ),
                    )
                    await event_bus.emit(
                        task_id,
                        ToolCallFinishedEvent(
                            step=step,
                            tool_call_id=tc.id,
                            tool_name=tc.name,
                            is_error=True,
                            content_preview=err_msg,
                        ),
                    )
                    task_messages.append(
                        ToolResultMessage(tool_call_id=tc.id, content=err_msg, is_error=True)
                    )
                    tracker.consecutive_errors += 1
                    continue

                try:
                    validated_args = tool.args_model.model_validate(tc.arguments)
                except ValidationError as exc:
                    err_msg = f"Invalid arguments for '{tc.name}': {exc}"
                    await event_bus.emit(
                        task_id,
                        ToolCallStartedEvent(
                            step=step, tool_call_id=tc.id, tool_name=tc.name, args=tc.arguments
                        ),
                    )
                    await event_bus.emit(
                        task_id,
                        ToolCallFinishedEvent(
                            step=step,
                            tool_call_id=tc.id,
                            tool_name=tc.name,
                            is_error=True,
                            content_preview=err_msg[:300],
                        ),
                    )
                    task_messages.append(
                        ToolResultMessage(tool_call_id=tc.id, content=err_msg, is_error=True)
                    )
                    tracker.consecutive_errors += 1
                    continue

                # Policy & approval check
                needs_approval = False
                approval_reason = ""
                if tc.name == "run_command":
                    cmd_str = str(getattr(validated_args, "command", ""))
                    pol_res = policy.evaluate(cmd_str)
                    if pol_res.decision == "deny":
                        err_msg = f"Command denied by policy ({pol_res.rule_id}): {pol_res.reason}"
                        await event_bus.emit(
                            task_id,
                            ToolCallStartedEvent(
                                step=step, tool_call_id=tc.id, tool_name=tc.name, args=tc.arguments
                            ),
                        )
                        await event_bus.emit(
                            task_id,
                            ToolCallFinishedEvent(
                                step=step,
                                tool_call_id=tc.id,
                                tool_name=tc.name,
                                is_error=True,
                                content_preview=err_msg,
                            ),
                        )
                        task_messages.append(
                            ToolResultMessage(tool_call_id=tc.id, content=err_msg, is_error=True)
                        )
                        tracker.consecutive_errors += 1
                        continue
                    if pol_res.decision == "require_approval":
                        needs_approval = True
                        approval_reason = pol_res.reason
                elif tool.risk == "dangerous":
                    needs_approval = True
                    approval_reason = f"Tool '{tc.name}' is classified as dangerous"

                if needs_approval:
                    approval_row = Approval(
                        task_id=task_id,
                        tool_call_id=tc.id,
                        tool_name=tc.name,
                        args_json=tc.arguments,
                        status=ApprovalStatus.PENDING.value,
                    )
                    async with session_factory() as session:
                        session.add(approval_row)
                        await session.commit()
                        await session.refresh(approval_row)

                    await _update_task(status=TaskStatus.WAITING_APPROVAL.value)
                    await event_bus.emit(
                        task_id,
                        ApprovalRequestedEvent(
                            step=step,
                            approval_id=str(approval_row.id),
                            tool_call_id=tc.id,
                            tool_name=tc.name,
                            args=tc.arguments,
                            risk=tool.risk,
                            reason=approval_reason,
                        ),
                    )
                    event_bus.emit_project_event(
                        project_id,
                        "task_status_changed",
                        {"task_id": str(task_id), "status": TaskStatus.WAITING_APPROVAL.value},
                    )

                    decision, reason = await wait_for_approval(approval_row)
                    await event_bus.emit(
                        task_id,
                        ApprovalResolvedEvent(
                            step=step,
                            approval_id=str(approval_row.id),
                            tool_call_id=tc.id,
                            decision=decision,
                            reason=reason,
                        ),
                    )
                    if cancel_event.is_set():
                        return await _finish(TaskStatus.CANCELLED, error="Task cancelled by user")

                    if decision != "approved":
                        await _update_task(status=TaskStatus.RUNNING.value)
                        denial_msg = f"Tool call '{tc.name}' was {decision} by user" + (
                            f": {reason}" if reason else "."
                        )
                        task_messages.append(
                            ToolResultMessage(tool_call_id=tc.id, content=denial_msg, is_error=True)
                        )
                        continue

                    await _update_task(status=TaskStatus.RUNNING.value)
                    event_bus.emit_project_event(
                        project_id,
                        "task_status_changed",
                        {"task_id": str(task_id), "status": TaskStatus.RUNNING.value},
                    )

                # Execute tool
                await event_bus.emit(
                    task_id,
                    ToolCallStartedEvent(
                        step=step, tool_call_id=tc.id, tool_name=tc.name, args=tc.arguments
                    ),
                )

                async def _emit_output(
                    stream_name: Stream,
                    data: bytes,
                    _tc_id: str = tc.id,
                    _step: int = step,
                ) -> None:
                    await event_bus.emit(
                        task_id,
                        ToolOutputDeltaEvent(
                            step=_step,
                            tool_call_id=_tc_id,
                            stream=stream_name,
                            delta=data.decode("utf-8", errors="replace"),
                        ),
                    )

                async def _on_file_change(
                    record: FileChangeRecord,
                    _step: int = step,
                    _changed: list[FileChangeRecord] = step_changed_files,
                ) -> None:
                    _changed.append(record)
                    async with session_factory() as session:
                        session.add(
                            FileChange(
                                task_id=task_id,
                                step=_step,
                                path=record.path,
                                kind=record.kind,
                                diff_text=record.diff_text,
                            )
                        )
                        await session.commit()
                    await event_bus.emit(
                        task_id,
                        FileChangedEvent(
                            step=_step,
                            path=record.path,
                            kind=record.kind,
                            diff_text=record.diff_text,
                        ),
                    )
                    event_bus.emit_project_event(
                        project_id,
                        "files_changed",
                        {"task_id": str(task_id), "path": record.path, "kind": record.kind},
                    )

                async def _on_propose_change(reason: str, suggestion: str) -> None:
                    nonlocal replan_request
                    replan_request = (reason, suggestion)
                    if on_propose_plan_change is not None:
                        await on_propose_plan_change(reason, suggestion)

                ctx = ToolContext(
                    sandbox=sandbox,
                    workspace_root=workspace_root,
                    task_id=task_id,
                    step=step,
                    cancel_event=cancel_event,
                    policy=policy,
                    emit_output=_emit_output,
                    on_file_change=_on_file_change,
                    requires_verification=requires_verification,
                    verified_actions=verified_actions,
                    on_ask_user=on_ask_user,
                    on_propose_plan_change=_on_propose_change,
                    research_runner=research_runner,
                    web_tools_handler=web_tools_handler,
                    process_manager=process_manager,
                    on_submit_diagnosis=on_submit_diagnosis,
                    failed_patch_hashes=failed_patch_hashes or set(),
                )

                t0 = time.perf_counter()
                try:
                    if (
                        require_diagnosis_before_patch
                        and not diagnosis_submitted
                        and tc.name in ("write_file", "edit_file", "apply_patch")
                    ):
                        result = ToolResult(
                            content=(
                                "Patching is disabled until a root-cause diagnosis is submitted. "
                                "Call `submit_diagnosis` first."
                            ),
                            is_error=True,
                        )
                    else:
                        result = await tool.run(validated_args, ctx)
                        if tc.name == "submit_diagnosis" and not result.is_error:
                            diagnosis_submitted = True
                except asyncio.CancelledError:
                    return await _finish(TaskStatus.CANCELLED, error="Task cancelled by user")
                except Exception as exc:
                    log.exception("tool_execution_error", tool=tc.name)
                    result = ToolResult(
                        content=f"Tool '{tc.name}' raised error: {exc}", is_error=True
                    )
                dur_ms = int((time.perf_counter() - t0) * 1000)

                if result.is_error:
                    tracker.consecutive_errors += 1
                else:
                    tracker.consecutive_errors = 0
                    step_had_success = True
                    if tc.name in ("run_command", "read_file", "write_file", "edit_file"):
                        verified_actions.append(f"{tc.name}:ok")
                for fc in step_changed_files:
                    if fc.path not in all_changed_files:
                        all_changed_files.append(fc.path)

                # Track stagnation signature
                sig = f"{tc.name}:{json.dumps(tc.arguments, sort_keys=True)}"
                recent_signatures.append(sig)
                if len(recent_signatures) > 6:
                    recent_signatures.pop(0)

                commit_sha: str | None = None
                if step_changed_files and tc == tool_calls[-1]:
                    commit_sha = await commit_step_snapshot(
                        workspace_root, step, f"{tc.name} ({len(step_changed_files)} file(s))"
                    )

                await event_bus.emit(
                    task_id,
                    ToolCallFinishedEvent(
                        step=step,
                        tool_call_id=tc.id,
                        tool_name=tc.name,
                        is_error=result.is_error,
                        duration_ms=dur_ms,
                        content_preview=result.content[:400],
                        commit_sha=commit_sha,
                    ),
                )
                task_messages.append(
                    ToolResultMessage(
                        tool_call_id=tc.id,
                        content=result.content,
                        is_error=result.is_error,
                    )
                )

                if tc.name in ("finish", "complete_step") and not result.is_error:
                    finished_summary = result.content

            if replan_request is not None:
                return LoopOutcome(
                    status="replan_requested",
                    changed_files=all_changed_files,
                    input_tokens=tracker.input_tokens,
                    output_tokens=tracker.output_tokens,
                    cost_usd=tracker.cost_usd,
                    steps=tracker.steps,
                    plan_change_reason=replan_request[0],
                    plan_change_suggestion=replan_request[1],
                )

            if finished_summary is not None:
                return await _finish(TaskStatus.COMPLETED, summary=finished_summary)

            # Stagnation check: 3 identical consecutive tool calls
            if len(recent_signatures) >= 3 and len(set(recent_signatures[-3:])) == 1:
                stagnation_warnings += 1
                if stagnation_warnings >= 2:
                    msg = f"Aborted due to repeated identical tool call: {recent_signatures[-1]}"
                    await event_bus.emit(
                        task_id, ErrorEvent(code="stagnation", message=msg, step=step)
                    )
                    return await _finish(TaskStatus.FAILED, error=msg)
                task_messages.append(
                    ChatMessage(
                        role="user",
                        content=(
                            "You have repeated the exact same tool call 3 times. "
                            "Do not repeat it again; try a different approach or finish."
                        ),
                    )
                )

            await _update_task(
                step_count=tracker.steps,
                input_tokens=tracker.input_tokens,
                output_tokens=tracker.output_tokens,
                cost_usd=tracker.cost_usd,
            )
            _ = step_had_success
    except asyncio.CancelledError:
        await _finish(TaskStatus.CANCELLED, error="Task cancelled")
        raise
    except Exception as exc:
        log.exception("agent_loop_unexpected_error")
        await event_bus.emit(
            task_id, ErrorEvent(code="internal_error", message=str(exc), step=tracker.steps)
        )
        return await _finish(TaskStatus.FAILED, error=str(exc))
