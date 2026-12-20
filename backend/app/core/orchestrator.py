"""Plan-driven Orchestrator coordinating Router, Planner, Executor, and Summarizer."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import select

from app.agents.base import AgentOutputError, TaskContext
from app.agents.planner import Plan, PlannerAgent, PlanStep, topological_order
from app.agents.router import IntentType, RouteDecision, RouterAgent
from app.agents.self_review import SelfReviewAgent
from app.agents.summarizer import SummarizerAgent
from app.core.agent_loop import ApprovalWaiter, run_agent_loop
from app.core.budget import TaskBudgets
from app.core.debug_loop import git_diff_since, git_head_sha
from app.core.events import (
    ClarificationAnsweredEvent,
    ClarificationRequestedEvent,
    ErrorEvent,
    EventBus,
    FinalGateResultEvent,
    PlanApprovalRequestedEvent,
    PlanCreatedEvent,
    PlanRevisedEvent,
    ProfileDetectedEvent,
    ProjectBriefUpdatedEvent,
    RegressionDetectedEvent,
    RouteDecidedEvent,
    SelfReviewFinishedEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TaskFinishedEvent,
    TaskStartedEvent,
    UserNoteDeliveredEvent,
)
from app.core.snapshots import ensure_git_repo
from app.core.state_machine import transition_state
from app.db.models import (
    Clarification,
    IntegrityFlag,
    PlanStepState,
    Project,
    ProjectBrief,
    Task,
    TaskStatus,
    UserNote,
    VerificationRun,
    utcnow,
)
from app.db.models import Plan as PlanRow
from app.llm.gateway import LLMGateway
from app.llm.types import ChatMessage, LLMRequest, LLMRequestMetadata
from app.sandbox.base import Sandbox
from app.sandbox.policies import CommandPolicy
from app.tools.registry import ToolRegistry
from app.verify.baseline import compare_baseline
from app.verify.profile import ProfileDetector
from app.verify.runner import VerificationRunner

logger = structlog.get_logger("app.core.orchestrator")

ClarificationWaiter = Callable[[Clarification], Awaitable[str]]
PlanApprovalWaiter = Callable[[int], Awaitable[bool]]


def _step_budget(task_budgets: TaskBudgets, complexity: str, remaining_steps: int) -> TaskBudgets:
    factor = {"low": 0.25, "medium": 0.4, "high": 0.6}.get(complexity, 0.4)
    step_max = max(4, min(remaining_steps, int(task_budgets.max_steps * factor)))
    tok_max = (
        max(2048, int(task_budgets.max_tokens * factor))
        if task_budgets.max_tokens is not None
        else None
    )
    return TaskBudgets(
        max_steps=step_max,
        max_tokens=tok_max,
        max_cost_usd=task_budgets.max_cost_usd,
        max_wall_clock_s=task_budgets.max_wall_clock_s,
        max_consecutive_errors=task_budgets.max_consecutive_errors,
    )


def _format_step_context(
    *,
    plan: Plan,
    step: PlanStep,
    completed_summaries: list[str],
    project_brief: str | None,
    research_block: str | None,
    user_notes: list[str],
) -> str:
    lines = ["## Current Execution Plan"]
    for s in plan.steps:
        lines.append(f"- [{s.status}] {s.id}: {s.title} ({s.kind})")
    lines.append("")
    lines.append(f"## Active Step: {step.id} — {step.title}")
    lines.append(f"Description: {step.description}")
    if step.acceptance_criteria:
        lines.append("Acceptance Criteria:")
        for ac in step.acceptance_criteria:
            lines.append(f"- {ac}")
    if completed_summaries:
        lines.append("\n## Completed Steps Summary")
        for cs in completed_summaries:
            lines.append(f"- {cs}")
    if project_brief:
        lines.append(f"\n## Project Brief\n{project_brief}")
    if research_block:
        lines.append(f"\n## Research Findings\n{research_block}")
    if user_notes:
        lines.append("\n## User Notes (incorporate into this step)")
        for note in user_notes:
            lines.append(f"- {note}")
    lines.append("\nWhen this step is done and verified, call `complete_step(summary, evidence)`.")
    return "\n".join(lines)


async def run_orchestrated_task(
    *,
    task_id: uuid.UUID,
    project: Project,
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
    wait_for_clarification: ClarificationWaiter,
    wait_for_plan_approval: PlanApprovalWaiter,
    forced_intent: IntentType | None = None,
    research_runner: Callable[[str, str], Awaitable[str]] | None = None,
    web_tools_handler: Any = None,
    max_replans: int = 3,
    context_window: int = 128_000,
) -> None:
    """Execute the full Phase 4 Router -> Planner -> Step Executor -> Summarizer pipeline."""
    log = logger.bind(task_id=str(task_id), project_id=str(project.id))
    current_state = "queued"
    total_in = 0
    total_out = 0
    total_cost = 0.0
    total_steps_used = 0

    async def _set_state(target: str, **extra_fields: Any) -> None:
        nonlocal current_state
        current_state = transition_state(current_state, target)
        async with session_factory() as session:
            row = await session.get(Task, task_id)
            if row is not None:
                row.state = current_state
                for k, v in extra_fields.items():
                    setattr(row, k, v)
                session.add(row)
                await session.commit()

    async def _finish(
        status: TaskStatus,
        *,
        summary: str | None = None,
        error: str | None = None,
    ) -> None:
        await _set_state(
            status.value,
            status=status.value,
            ended_at=utcnow(),
            step_count=total_steps_used,
            input_tokens=total_in,
            output_tokens=total_out,
            cost_usd=total_cost,
            final_summary=summary,
            error=error,
        )
        await event_bus.emit(
            task_id,
            TaskFinishedEvent(
                status=status.value,
                summary=summary,
                error=error,
                step_count=total_steps_used,
                input_tokens=total_in,
                output_tokens=total_out,
                cost_usd=total_cost,
            ),
        )
        event_bus.emit_project_event(
            project.id,
            "task_status_changed",
            {"task_id": str(task_id), "status": status.value},
        )

    async def _ask_user_impl(question: str, options: list[str]) -> str:
        prev_state = current_state
        async with session_factory() as session:
            clar = Clarification(
                task_id=task_id,
                question=question,
                options_json=options,
                status="pending",
            )
            session.add(clar)
            await session.commit()
            await session.refresh(clar)

        await _set_state("waiting_user", status=TaskStatus.RUNNING.value)
        await event_bus.emit(
            task_id,
            ClarificationRequestedEvent(
                clarification_id=str(clar.id),
                question=question,
                options=options,
            ),
        )
        answer = await wait_for_clarification(clar)
        await event_bus.emit(
            task_id,
            ClarificationAnsweredEvent(clarification_id=str(clar.id), answer=answer),
        )
        await _set_state(prev_state)
        return answer

    async def _drain_user_notes() -> list[str]:
        delivered: list[str] = []
        async with session_factory() as session:
            stmt = select(UserNote).where(UserNote.task_id == task_id, UserNote.status == "pending")
            res = await session.execute(stmt)
            rows = list(res.scalars().all())
            for r in rows:
                r.status = "delivered"
                r.delivered_at = utcnow()
                session.add(r)
                delivered.append(r.content)
            await session.commit()
        for r in rows:
            await event_bus.emit(
                task_id,
                UserNoteDeliveredEvent(note_id=str(r.id), content=r.content),
            )
        return delivered

    async def _save_plan_version(plan: Plan, *, version: int, created_by: str) -> PlanRow:
        async with session_factory() as session:
            prow = PlanRow(
                task_id=task_id,
                version=version,
                goal=plan.goal,
                plan_json=plan.model_dump(),
                created_by=created_by,
            )
            session.add(prow)
            await session.commit()
            await session.refresh(prow)

            for s in plan.steps:
                session.add(
                    PlanStepState(
                        plan_id=prow.id,
                        step_id=s.id,
                        status=s.status,
                    )
                )
            trow = await session.get(Task, task_id)
            if trow is not None:
                trow.plan_version = version
                session.add(trow)
            await session.commit()
        return prow

    # Load prior task context + ProjectBrief
    prior_goal: str | None = None
    prior_summary: str | None = None
    prior_status: str | None = None
    project_brief_text: str | None = None

    async with session_factory() as session:
        trow = await session.get(Task, task_id)
        if trow and trow.parent_task_id:
            parent = await session.get(Task, trow.parent_task_id)
            if parent:
                prior_goal = parent.goal
                prior_summary = parent.final_summary
                prior_status = parent.status
        brief_row = await session.get(ProjectBrief, project.id)
        if brief_row:
            project_brief_text = brief_row.brief_text

    await _set_state("routing", status=TaskStatus.RUNNING.value, started_at=utcnow())
    await event_bus.emit(
        task_id,
        TaskStartedEvent(project_id=str(project.id), goal=goal, model=model),
    )
    event_bus.emit_project_event(
        project.id,
        "task_status_changed",
        {"task_id": str(task_id), "status": TaskStatus.RUNNING.value},
    )

    agent_ctx = TaskContext(
        task_id=task_id,
        project_id=project.id,
        goal=goal,
        workspace_root=workspace_root,
        gateway=gateway,
        event_bus=event_bus,
        model_override=model if model else None,
        prior_task_goal=prior_goal,
        prior_task_summary=prior_summary,
        prior_task_status=prior_status,
        project_brief=project_brief_text,
    )

    try:
        # 1. ROUTING
        threshold = float(project.settings_json.get("router_threshold", 0.55))
        router = RouterAgent(confidence_threshold=threshold)
        route_res = await router.route(agent_ctx, forced_intent=forced_intent)
        total_in += route_res.input_tokens
        total_out += route_res.output_tokens
        total_cost += route_res.cost_usd
        decision: RouteDecision = route_res.output

        async with session_factory() as session:
            trow = await session.get(Task, task_id)
            if trow is not None:
                trow.intent = decision.intent
                trow.route_json = decision.model_dump()
                session.add(trow)
                await session.commit()

        await event_bus.emit(
            task_id,
            RouteDecidedEvent(
                intent=decision.intent,
                confidence=decision.confidence,
                requires_plan=decision.requires_plan,
                needs_research=decision.needs_research,
                needs_clarification=decision.needs_clarification,
                tool_allowlist=decision.tool_allowlist,
                rationale=decision.rationale,
            ),
        )

        if decision.needs_clarification and decision.clarifying_question:
            answer = await _ask_user_impl(decision.clarifying_question, [])
            agent_ctx.goal = f"{goal}\n\nUser clarification: {answer}"

        # Direct chat (no sandbox, no plan)
        if decision.intent == "chat":
            await _set_state("summarizing")
            chat_resp = await gateway.complete(
                LLMRequest(
                    model=model,
                    messages=[
                        ChatMessage(
                            role="system", content="You are MyEngineer, a helpful AI assistant."
                        ),
                        ChatMessage(role="user", content=agent_ctx.goal),
                    ],
                    metadata=LLMRequestMetadata(project_id=project.id, purpose="chat"),
                )
            )
            total_in += chat_resp.usage.input_tokens
            total_out += chat_resp.usage.output_tokens
            total_cost += float(chat_resp.usage.cost_usd or 0.0)
            await _finish(TaskStatus.COMPLETED, summary=chat_resp.text)
            return

        # Direct explain (read-only tools, no plan)
        if decision.intent == "explain" and not decision.requires_plan:
            await _set_state("executing")
            await sandbox.start()
            outcome = await run_agent_loop(
                task_id=task_id,
                project_id=project.id,
                goal=agent_ctx.goal,
                model=model,
                workspace_root=workspace_root,
                session_factory=session_factory,
                gateway=gateway,
                sandbox=sandbox,
                registry=registry,
                event_bus=event_bus,
                policy=policy,
                budgets=TaskBudgets(max_steps=router.get_intent_config("explain").max_steps),
                cancel_event=cancel_event,
                wait_for_approval=wait_for_approval,
                context_window=context_window,
                tool_allowlist=decision.tool_allowlist,
                step_mode=True,
                extra_system_context=project_brief_text,
            )
            total_in += outcome.input_tokens
            total_out += outcome.output_tokens
            total_cost += outcome.cost_usd
            total_steps_used += outcome.steps
            if outcome.status == "cancelled":
                await _finish(TaskStatus.CANCELLED, error=outcome.error)
            elif outcome.status == "failed":
                await _finish(TaskStatus.FAILED, error=outcome.error)
            else:
                await _finish(TaskStatus.COMPLETED, summary=outcome.summary)
            return

        # 2. PLANNING
        await _set_state("planning")
        intent_cfg = router.get_intent_config(decision.intent)
        planner = PlannerAgent()
        plan_res = await planner.plan_with_validation(
            agent_ctx,
            intent=decision.intent,
            min_steps=intent_cfg.min_plan_steps,
            max_steps=intent_cfg.max_plan_steps,
        )
        total_in += plan_res.input_tokens
        total_out += plan_res.output_tokens
        total_cost += plan_res.cost_usd
        plan: Plan = plan_res.output
        plan_version = 1
        plan_row = await _save_plan_version(plan, version=plan_version, created_by="planner")

        await event_bus.emit(
            task_id,
            PlanCreatedEvent(
                version=plan_version,
                goal=plan.goal,
                steps=[s.model_dump() for s in plan.steps],
                created_by="planner",
            ),
        )

        if plan.open_questions:
            q_text = "\n".join(f"- {q}" for q in plan.open_questions)
            ans = await _ask_user_impl(f"Please clarify before execution:\n{q_text}", [])
            agent_ctx.goal = f"{agent_ctx.goal}\n\nUser clarification: {ans}"

        if project.settings_json.get("plan_review_mode") == "require_approval":
            await _set_state("awaiting_plan_approval")
            await event_bus.emit(task_id, PlanApprovalRequestedEvent(version=plan_version))
            approved = await wait_for_plan_approval(plan_version)
            if not approved or cancel_event.is_set():
                await _finish(TaskStatus.CANCELLED, error="Plan rejected or cancelled by user")
                return
            # Reload latest plan version in case user edited it
            async with session_factory() as session:
                latest_stmt = (
                    select(PlanRow)
                    .where(PlanRow.task_id == task_id)
                    .order_by(PlanRow.version.desc())  # type: ignore[attr-defined]
                    .limit(1)
                )
                latest_row = (await session.execute(latest_stmt)).scalar_one_or_none()
                if latest_row is not None:
                    plan_row = latest_row
                    plan_version = latest_row.version
                    plan = Plan.model_validate(latest_row.plan_json)

        # 3. EXECUTING STEPS
        await _set_state("executing")
        await sandbox.start()
        await ensure_git_repo(workspace_root)

        completed_summaries: list[str] = []
        changed_files: list[str] = []
        replans_used = 0
        research_block: str | None = None

        while True:
            ordered = topological_order(plan.steps)
            next_step = next((s for s in ordered if s.status == "pending"), None)
            if next_step is None:
                break

            if cancel_event.is_set():
                await _finish(TaskStatus.CANCELLED, error="Task cancelled by user")
                return

            user_notes = await _drain_user_notes()
            next_step.status = "in_progress"
            async with session_factory() as session:
                st_row = (
                    await session.execute(
                        select(PlanStepState).where(
                            PlanStepState.plan_id == plan_row.id,
                            PlanStepState.step_id == next_step.id,
                        )
                    )
                ).scalar_one_or_none()
                if st_row is not None:
                    st_row.status = "in_progress"
                    st_row.started_at = utcnow()
                    st_row.attempts += 1
                    session.add(st_row)
                    await session.commit()

            await event_bus.emit(
                task_id,
                StepStartedEvent(
                    plan_step_id=next_step.id,
                    title=next_step.title,
                    kind=next_step.kind,
                ),
            )

            remaining = max(1, budgets.max_steps - total_steps_used)
            step_budgets = _step_budget(budgets, next_step.complexity, remaining)
            step_ctx_text = _format_step_context(
                plan=plan,
                step=next_step,
                completed_summaries=completed_summaries,
                project_brief=project_brief_text,
                research_block=research_block,
                user_notes=user_notes,
            )

            t_step0 = time.perf_counter()
            outcome = await run_agent_loop(
                task_id=task_id,
                project_id=project.id,
                goal=f"{agent_ctx.goal}\n\nCurrent Step ({next_step.id}): {next_step.title}",
                model=model,
                workspace_root=workspace_root,
                session_factory=session_factory,
                gateway=gateway,
                sandbox=sandbox,
                registry=registry,
                event_bus=event_bus,
                policy=policy,
                budgets=step_budgets,
                cancel_event=cancel_event,
                wait_for_approval=wait_for_approval,
                context_window=context_window,
                tool_allowlist=decision.tool_allowlist,
                step_mode=True,
                extra_system_context=step_ctx_text,
                requires_verification=bool(
                    next_step.kind in ("implement", "verify") and next_step.acceptance_criteria
                ),
                on_ask_user=_ask_user_impl,
                research_runner=research_runner,
                web_tools_handler=web_tools_handler,
            )
            step_dur_ms = int((time.perf_counter() - t_step0) * 1000)
            total_in += outcome.input_tokens
            total_out += outcome.output_tokens
            total_cost += outcome.cost_usd
            total_steps_used += outcome.steps
            for cf in outcome.changed_files:
                if cf not in changed_files:
                    changed_files.append(cf)

            if outcome.status == "cancelled":
                await _finish(TaskStatus.CANCELLED, error=outcome.error)
                return

            if outcome.status == "completed":
                next_step.status = "done"
                step_sum = outcome.summary or f"Completed {next_step.title}"
                completed_summaries.append(f"{next_step.id} ({next_step.title}): {step_sum}")
                async with session_factory() as session:
                    st_row = (
                        await session.execute(
                            select(PlanStepState).where(
                                PlanStepState.plan_id == plan_row.id,
                                PlanStepState.step_id == next_step.id,
                            )
                        )
                    ).scalar_one_or_none()
                    if st_row is not None:
                        st_row.status = "done"
                        st_row.ended_at = utcnow()
                        st_row.summary = step_sum
                        st_row.tokens = outcome.input_tokens + outcome.output_tokens
                        st_row.cost_usd = outcome.cost_usd
                        session.add(st_row)
                        await session.commit()
                await event_bus.emit(
                    task_id,
                    StepFinishedEvent(
                        plan_step_id=next_step.id,
                        status="done",
                        summary=step_sum,
                        duration_ms=step_dur_ms,
                    ),
                )
                continue

            # Step failed or replan requested
            next_step.status = "failed"
            fail_reason = outcome.plan_change_reason or outcome.error or "Step failed"
            async with session_factory() as session:
                st_row = (
                    await session.execute(
                        select(PlanStepState).where(
                            PlanStepState.plan_id == plan_row.id,
                            PlanStepState.step_id == next_step.id,
                        )
                    )
                ).scalar_one_or_none()
                if st_row is not None:
                    st_row.status = "failed"
                    st_row.ended_at = utcnow()
                    st_row.error = fail_reason
                    session.add(st_row)
                    await session.commit()
            await event_bus.emit(
                task_id,
                StepFinishedEvent(
                    plan_step_id=next_step.id,
                    status="failed",
                    error=fail_reason,
                    duration_ms=step_dur_ms,
                ),
            )

            if replans_used >= max_replans:
                await _finish(
                    TaskStatus.FAILED,
                    error=(
                        f"Step '{next_step.id}' failed and max replans "
                        f"({max_replans}) reached: {fail_reason}"
                    ),
                )
                return

            replans_used += 1
            await _set_state("replanning")
            rev_res = await planner.revise(
                agent_ctx,
                plan=plan,
                trigger=fail_reason,
                evidence=outcome.plan_change_suggestion or fail_reason,
                intent=decision.intent,
                min_steps=intent_cfg.min_plan_steps,
                max_steps=intent_cfg.max_plan_steps,
            )
            total_in += rev_res.input_tokens
            total_out += rev_res.output_tokens
            total_cost += rev_res.cost_usd
            plan = rev_res.output
            plan_version += 1
            plan_row = await _save_plan_version(plan, version=plan_version, created_by="replan")
            await event_bus.emit(
                task_id,
                PlanRevisedEvent(
                    version=plan_version,
                    trigger=fail_reason,
                    steps=[s.model_dump() for s in plan.steps],
                    created_by="replan",
                ),
            )
            await _set_state("executing")

        # 4. FINAL GATE + SELF REVIEW + SUMMARIZING + PROJECT BRIEF
        final_status = TaskStatus.COMPLETED
        if changed_files:
            profile = ProfileDetector().detect(workspace_root)
            if profile.languages or profile.commands:
                await event_bus.emit(
                    task_id,
                    ProfileDetectedEvent(
                        languages=profile.languages,
                        test_framework=profile.test_framework,
                        confidence=profile.confidence,
                    ),
                )
            test_specs = profile.commands.get("test", [])
            if test_specs:
                v_runner = VerificationRunner()
                gate_res = await v_runner.run(
                    kind="test",
                    command=test_specs[0].command,
                    sandbox=sandbox,
                    workspace_root=workspace_root,
                    task_id=task_id,
                    event_bus=event_bus,
                    rerun_flaky=False,
                )
                comp = compare_baseline([], gate_res.failures)
                async with session_factory() as session:
                    flags = (
                        (
                            await session.execute(
                                select(IntegrityFlag).where(
                                    IntegrityFlag.task_id == task_id,
                                    IntegrityFlag.status == "flagged",
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    session.add(
                        VerificationRun(
                            task_id=task_id,
                            project_id=project.id,
                            kind="test",
                            command=gate_res.command,
                            status=gate_res.status,
                            exit_code=gate_res.exit_code,
                            duration_ms=gate_res.duration_ms,
                            summary=gate_res.summary,
                            results_json={"failures": [f.model_dump() for f in gate_res.failures]},
                            raw_output_path=gate_res.raw_output_ref,
                        )
                    )
                    await session.commit()
                gate_passed = (
                    gate_res.status == "passed" and not comp.has_regressions and len(flags) == 0
                )
                await event_bus.emit(
                    task_id,
                    FinalGateResultEvent(
                        passed=gate_passed,
                        new_failures=len(comp.new_failures),
                        still_failing=len(comp.still_failing),
                        fixed=len(comp.fixed),
                        integrity_flags=len(flags),
                    ),
                )
                if not gate_passed:
                    if comp.has_regressions:
                        await event_bus.emit(
                            task_id,
                            RegressionDetectedEvent(
                                new_failure_count=len(comp.new_failures),
                                names=[f.name for f in comp.new_failures[:5]],
                            ),
                        )
                    final_status = TaskStatus.COMPLETED_WITH_ISSUES

            # Optional advisory self-review (fast role, tool-less)
            head_sha = await git_head_sha(workspace_root)
            diff_preview = await git_diff_since(
                workspace_root, f"{head_sha}~1" if head_sha else None
            )
            if diff_preview:
                agent_ctx.extra["diff_text"] = diff_preview
                try:
                    sr_res = await SelfReviewAgent().run(agent_ctx)
                    await event_bus.emit(
                        task_id,
                        SelfReviewFinishedEvent(
                            findings=sr_res.output.findings,
                            approved=sr_res.output.approved,
                        ),
                    )
                except AgentOutputError:
                    pass

        await _set_state("summarizing")
        agent_ctx.extra["step_summaries"] = completed_summaries
        agent_ctx.extra["changed_files"] = changed_files
        agent_ctx.extra["research_block"] = research_block or ""

        summarizer = SummarizerAgent()
        try:
            sum_res = await summarizer.run(agent_ctx)
            total_in += sum_res.input_tokens
            total_out += sum_res.output_tokens
            total_cost += sum_res.cost_usd
            final_summary = sum_res.output.final_summary
            new_brief = sum_res.output.project_brief
        except AgentOutputError:
            final_summary = "\n".join(completed_summaries) or "Task completed."
            new_brief = project_brief_text or ""

        if new_brief:
            async with session_factory() as session:
                brief_row = await session.get(ProjectBrief, project.id)
                if brief_row is None:
                    brief_row = ProjectBrief(
                        project_id=project.id,
                        brief_text=new_brief,
                        source_task_id=task_id,
                    )
                else:
                    brief_row.brief_text = new_brief
                    brief_row.updated_at = utcnow()
                    brief_row.source_task_id = task_id
                session.add(brief_row)
                await session.commit()
            await event_bus.emit(
                task_id,
                ProjectBriefUpdatedEvent(project_id=str(project.id), brief_text=new_brief),
            )

        await _finish(final_status, summary=final_summary)
    except asyncio.CancelledError:
        await _finish(TaskStatus.CANCELLED, error="Task cancelled")
        raise
    except AgentOutputError as exc:
        await event_bus.emit(task_id, ErrorEvent(code=exc.code, message=exc.message))
        await _finish(TaskStatus.FAILED, error=exc.message)
    except Exception as exc:
        log.exception("orchestrator_unexpected_error")
        await event_bus.emit(task_id, ErrorEvent(code="internal_error", message=str(exc)))
        await _finish(TaskStatus.FAILED, error=str(exc))
