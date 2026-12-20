"""TaskManager: background task orchestration, concurrency locks, approvals, and crash recovery."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import structlog
from anyio import to_thread
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import select

from app.config import Settings
from app.core.agent_loop import run_agent_loop
from app.core.budget import TaskBudgets
from app.core.events import EventBus, TaskFinishedEvent
from app.db.models import Approval, ApprovalStatus, Project, Task, TaskStatus, utcnow
from app.errors import ConflictError, NotFoundError
from app.llm.base import LLMProvider
from app.llm.gateway import LLMGateway
from app.llm.registry import ModelRegistry
from app.llm.usage import UsageService
from app.sandbox.manager import SandboxManager
from app.sandbox.policies import CommandPolicy
from app.services.credential_service import CredentialService
from app.tools.registry import ToolRegistry

logger = structlog.get_logger("app.core.task_manager")


class _PendingApproval:
    def __init__(self) -> None:
        self.event = asyncio.Event()
        self.decision: Literal["approved", "denied", "expired"] = "expired"
        self.reason: str | None = None


class TaskManager:
    """Manages active agent tasks, per-project locks, approvals, and clean shutdown."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        model_registry: ModelRegistry,
        event_bus: EventBus,
        sandbox_manager: SandboxManager,
        tool_registry: ToolRegistry,
        command_policy: CommandPolicy | None = None,
        provider_overrides_fn: Callable[[], dict[str, LLMProvider]] | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._model_registry = model_registry
        self._event_bus = event_bus
        self._sandbox_manager = sandbox_manager
        self._tool_registry = tool_registry
        self._policy = command_policy or CommandPolicy()
        self._provider_overrides_fn = provider_overrides_fn or (lambda: {})

        self._active_by_project: dict[uuid.UUID, uuid.UUID] = {}
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._cancel_events: dict[uuid.UUID, asyncio.Event] = {}
        self._pending_approvals: dict[uuid.UUID, _PendingApproval] = {}
        self._semaphore = asyncio.Semaphore(settings.agent_max_concurrent_tasks)
        self._lock = asyncio.Lock()

    def is_project_running(self, project_id: uuid.UUID) -> bool:
        """Return True if an agent task is currently active for project_id."""
        return project_id in self._active_by_project

    async def recover_interrupted_tasks(self) -> int:
        """Mark any tasks left in running/waiting_approval state on startup as interrupted."""
        count = 0
        async with self._session_factory() as session:
            stmt = select(Task).where(
                Task.status.in_(  # type: ignore[attr-defined]
                    [
                        TaskStatus.RUNNING.value,
                        TaskStatus.WAITING_APPROVAL.value,
                        TaskStatus.QUEUED.value,
                    ]
                )
            )
            res = await session.execute(stmt)
            rows = res.scalars().all()
            for row in rows:
                row.status = TaskStatus.INTERRUPTED.value
                row.ended_at = utcnow()
                row.error = "Task interrupted by server restart"
                session.add(row)
                count += 1
            await session.commit()

            for row in rows:
                await self._event_bus.emit(
                    row.id,
                    TaskFinishedEvent(
                        status=TaskStatus.INTERRUPTED.value,
                        error=row.error,
                        step_count=row.step_count,
                        input_tokens=row.input_tokens,
                        output_tokens=row.output_tokens,
                        cost_usd=row.cost_usd,
                    ),
                )
        if count:
            logger.warning("recovered_interrupted_tasks", count=count)
        return count

    async def start_task(
        self,
        *,
        project: Project,
        goal: str,
        model: str,
        budgets: TaskBudgets | None = None,
    ) -> Task:
        """Create a Task record and launch its background agent loop."""
        async with self._lock:
            if project.id in self._active_by_project:
                raise ConflictError(
                    f"Project '{project.id}' already has an active task running",
                    code="task_already_running",
                )

            task = Task(
                project_id=project.id,
                goal=goal,
                status=TaskStatus.QUEUED.value,
                model=model,
            )
            async with self._session_factory() as session:
                session.add(task)
                await session.commit()
                await session.refresh(task)

            self._active_by_project[project.id] = task.id
            cancel_ev = asyncio.Event()
            self._cancel_events[task.id] = cancel_ev

            resolved_budgets = budgets or TaskBudgets(
                max_steps=self._settings.agent_max_steps,
                max_consecutive_errors=self._settings.agent_max_consecutive_errors,
            )

            bg = asyncio.create_task(
                self._run_task(
                    task_id=task.id,
                    project=project,
                    goal=goal,
                    model=model,
                    budgets=resolved_budgets,
                    cancel_event=cancel_ev,
                )
            )
            self._tasks[task.id] = bg
            return task

    async def _run_task(
        self,
        *,
        task_id: uuid.UUID,
        project: Project,
        goal: str,
        model: str,
        budgets: TaskBudgets,
        cancel_event: asyncio.Event,
    ) -> None:
        try:
            async with self._semaphore:
                workspace_root = await to_thread.run_sync(
                    lambda: Path(project.workspace_path).resolve()
                )
                network_allowlist = bool(project.settings_json.get("network_allowlist", False))
                sandbox = self._sandbox_manager.get_sandbox(
                    project.id,
                    workspace_root,
                    network_allowlist=network_allowlist,
                )

                # Resolve context window from catalog
                _, _, catalog_info = self._model_registry.resolve_model(model)
                context_window = catalog_info.context_window if catalog_info else 128_000

                async def _wait_for_approval(
                    approval: Approval,
                ) -> tuple[Literal["approved", "denied", "expired"], str | None]:
                    pending = _PendingApproval()
                    self._pending_approvals[approval.id] = pending
                    try:
                        await asyncio.wait_for(
                            pending.event.wait(),
                            timeout=self._settings.agent_approval_timeout_s,
                        )
                    except TimeoutError:
                        pending.decision = "expired"
                        pending.reason = "Approval timed out"
                        async with self._session_factory() as session:
                            row = await session.get(Approval, approval.id)
                            if row is not None and row.status == ApprovalStatus.PENDING.value:
                                row.status = ApprovalStatus.EXPIRED.value
                                row.decided_at = utcnow()
                                row.reason = pending.reason
                                session.add(row)
                                await session.commit()
                    finally:
                        self._pending_approvals.pop(approval.id, None)
                    return pending.decision, pending.reason

                async with self._session_factory() as session:
                    creds = CredentialService(
                        session=session,
                        settings=self._settings,
                        registry=self._model_registry,
                    )
                    usage = UsageService(session=session)
                    gateway = LLMGateway(
                        settings=self._settings,
                        registry=self._model_registry,
                        credentials=creds,
                        usage_service=usage,
                        provider_overrides=self._provider_overrides_fn(),
                    )
                    await run_agent_loop(
                        task_id=task_id,
                        project_id=project.id,
                        goal=goal,
                        model=model,
                        workspace_root=workspace_root,
                        session_factory=self._session_factory,
                        gateway=gateway,
                        sandbox=sandbox,
                        registry=self._tool_registry,
                        event_bus=self._event_bus,
                        policy=self._policy,
                        budgets=budgets,
                        cancel_event=cancel_event,
                        wait_for_approval=_wait_for_approval,
                        context_window=context_window,
                    )
        except asyncio.CancelledError:
            async with self._session_factory() as session:
                row = await session.get(Task, task_id)
                if row is not None and row.status in (
                    TaskStatus.QUEUED.value,
                    TaskStatus.RUNNING.value,
                    TaskStatus.WAITING_APPROVAL.value,
                ):
                    row.status = TaskStatus.CANCELLED.value
                    row.ended_at = utcnow()
                    row.error = "Task cancelled by user"
                    session.add(row)
                    await session.commit()
                    await self._event_bus.emit(
                        task_id,
                        TaskFinishedEvent(
                            status=TaskStatus.CANCELLED.value,
                            error=row.error,
                            step_count=row.step_count,
                            input_tokens=row.input_tokens,
                            output_tokens=row.output_tokens,
                            cost_usd=row.cost_usd,
                        ),
                    )
        finally:
            await self._event_bus.flush(task_id)
            self._active_by_project.pop(project.id, None)
            self._tasks.pop(task_id, None)
            self._cancel_events.pop(task_id, None)

    async def cancel_task(self, task_id: uuid.UUID) -> None:
        """Signal cancellation for a running task."""
        ev = self._cancel_events.get(task_id)
        if ev is not None:
            ev.set()
        # Also unblock any pending approvals for this task
        async with self._session_factory() as session:
            stmt = select(Approval).where(
                Approval.task_id == task_id,
                Approval.status == ApprovalStatus.PENDING.value,
            )
            res = await session.execute(stmt)
            for row in res.scalars().all():
                pending = self._pending_approvals.get(row.id)
                if pending is not None:
                    pending.decision = "denied"
                    pending.reason = "Task cancelled"
                    pending.event.set()
                row.status = ApprovalStatus.DENIED.value
                row.decided_at = utcnow()
                row.reason = "Task cancelled"
                session.add(row)
            await session.commit()

        bg = self._tasks.get(task_id)
        if bg is not None and not bg.done():
            bg.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(bg), timeout=2.0)

    async def resolve_approval(
        self,
        *,
        task_id: uuid.UUID,
        approval_id: uuid.UUID,
        decision: Literal["approve", "deny"],
        reason: str | None = None,
    ) -> Approval:
        """Approve or deny a pending tool call approval."""
        async with self._session_factory() as session:
            approval = await session.get(Approval, approval_id)
            if approval is None or approval.task_id != task_id:
                raise NotFoundError(f"Approval '{approval_id}' not found")
            if approval.status != ApprovalStatus.PENDING.value:
                raise ConflictError(
                    f"Approval '{approval_id}' is already {approval.status}",
                    code="approval_already_resolved",
                )
            mapped: Literal["approved", "denied"] = (
                "approved" if decision == "approve" else "denied"
            )
            approval.status = mapped
            approval.decided_at = utcnow()
            approval.reason = reason
            session.add(approval)
            await session.commit()
            await session.refresh(approval)

        pending = self._pending_approvals.get(approval_id)
        if pending is not None:
            pending.decision = mapped
            pending.reason = reason
            pending.event.set()
        return approval

    async def shutdown(self) -> None:
        """Cancel all active tasks on server shutdown."""
        for task_id in list(self._tasks.keys()):
            await self.cancel_task(task_id)
