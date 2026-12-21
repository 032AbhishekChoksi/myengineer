"""Pre-flight and mid-flight quota enforcement and cost estimation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.models import Quota, QuotaUsage, Task, TaskStatus, utcnow
from app.errors import AppError

_INTENT_AVG_TOKENS = {
    "chat": 1500,
    "explain": 6000,
    "research": 18000,
    "run_or_test": 10000,
    "fix_bug": 25000,
    "add_feature": 40000,
    "build": 65000,
}


class QuotaExceededError(AppError):
    """Raised when a pre-flight or mid-flight quota is exceeded."""

    def __init__(self, message: str, *, limiting_quota: str) -> None:
        super().__init__(code=f"quota_exceeded:{limiting_quota}", message=message, status_code=429)
        self.limiting_quota = limiting_quota


@dataclass(frozen=True)
class CostEstimate:
    """Estimated token and USD cost for a task before starting."""

    intent: str
    estimated_tokens: int
    estimated_cost_usd: float


def estimate_task_cost(
    *,
    intent: str = "build",
    input_cost_per_1m: float = 3.0,
    output_cost_per_1m: float = 15.0,
) -> CostEstimate:
    """Estimate pre-flight cost from historical intent averages and model pricing."""
    total_tokens = _INTENT_AVG_TOKENS.get(intent, 25000)
    in_tok = int(total_tokens * 0.75)
    out_tok = total_tokens - in_tok
    cost = (in_tok / 1_000_000) * input_cost_per_1m + (out_tok / 1_000_000) * output_cost_per_1m
    return CostEstimate(
        intent=intent,
        estimated_tokens=total_tokens,
        estimated_cost_usd=round(cost, 4),
    )


def current_period_ym(now: datetime | None = None) -> str:
    dt = now or datetime.now(UTC)
    return dt.strftime("%Y-%m")


class QuotaService:
    """Checks and records per-org, per-user, and per-project resource quotas."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _get_quota(self, scope_type: str, scope_id: uuid.UUID) -> Quota | None:
        return (
            await self._session.execute(
                select(Quota).where(Quota.scope_type == scope_type, Quota.scope_id == scope_id)
            )
        ).scalar_one_or_none()

    async def _get_or_create_usage(
        self, scope_type: str, scope_id: uuid.UUID, period: str
    ) -> QuotaUsage:
        row = (
            await self._session.execute(
                select(QuotaUsage).where(
                    QuotaUsage.scope_type == scope_type,
                    QuotaUsage.scope_id == scope_id,
                    QuotaUsage.period_ym == period,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = QuotaUsage(
                scope_type=scope_type,
                scope_id=scope_id,
                period_ym=period,
                updated_at=utcnow(),
            )
            self._session.add(row)
            await self._session.flush()
        return row

    async def check_preflight(
        self,
        *,
        org_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
    ) -> None:
        """Enforce all configured quotas before starting a task."""
        period = current_period_ym()
        scopes: list[tuple[str, uuid.UUID]] = []
        if org_id is not None:
            scopes.append(("org", org_id))
        if user_id is not None:
            scopes.append(("user", user_id))
        if project_id is not None:
            scopes.append(("project", project_id))

        for scope_type, scope_id in scopes:
            quota = await self._get_quota(scope_type, scope_id)
            if quota is None:
                continue
            usage = await self._get_or_create_usage(scope_type, scope_id, period)

            if quota.monthly_cost_usd is not None and usage.cost_usd >= quota.monthly_cost_usd:
                raise QuotaExceededError(
                    f"{scope_type} monthly cost quota exceeded "
                    f"(${usage.cost_usd:.2f}/${quota.monthly_cost_usd:.2f})",
                    limiting_quota=f"{scope_type}.monthly_cost_usd",
                )
            if quota.monthly_tokens is not None and usage.tokens >= quota.monthly_tokens:
                raise QuotaExceededError(
                    f"{scope_type} monthly token quota exceeded "
                    f"({usage.tokens}/{quota.monthly_tokens})",
                    limiting_quota=f"{scope_type}.monthly_tokens",
                )
            if (
                quota.monthly_sandbox_cpu_s is not None
                and usage.sandbox_cpu_s >= quota.monthly_sandbox_cpu_s
            ):
                raise QuotaExceededError(
                    f"{scope_type} monthly sandbox CPU quota exceeded",
                    limiting_quota=f"{scope_type}.monthly_sandbox_cpu_s",
                )
            if (
                quota.max_storage_bytes is not None
                and usage.storage_bytes >= quota.max_storage_bytes
            ):
                raise QuotaExceededError(
                    f"{scope_type} storage quota exceeded",
                    limiting_quota=f"{scope_type}.max_storage_bytes",
                )
            if (
                quota.monthly_browser_min is not None
                and usage.browser_min >= quota.monthly_browser_min
            ):
                raise QuotaExceededError(
                    f"{scope_type} monthly browser minutes quota exceeded",
                    limiting_quota=f"{scope_type}.monthly_browser_min",
                )
            if quota.max_concurrent_tasks is not None and scope_type == "org":
                active_res = await self._session.execute(
                    select(func.count(Task.id)).where(  # type: ignore[arg-type]
                        Task.org_id == scope_id,
                        Task.status.in_(  # type: ignore[attr-defined]
                            [TaskStatus.QUEUED.value, TaskStatus.RUNNING.value]
                        ),
                    )
                )
                active_count = int(active_res.scalar_one() or 0)
                if active_count >= quota.max_concurrent_tasks:
                    raise QuotaExceededError(
                        f"Concurrent task limit reached "
                        f"({active_count}/{quota.max_concurrent_tasks})",
                        limiting_quota="org.max_concurrent_tasks",
                    )

    async def record_usage(
        self,
        *,
        org_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        cost_usd: float = 0.0,
        tokens: int = 0,
        sandbox_cpu_s: int = 0,
        browser_min: int = 0,
    ) -> None:
        """Increment monthly quota usage counters for applicable scopes."""
        period = current_period_ym()
        for scope_type, scope_id in (
            ("org", org_id),
            ("user", user_id),
            ("project", project_id),
        ):
            if scope_id is None:
                continue
            usage = await self._get_or_create_usage(scope_type, scope_id, period)
            usage.cost_usd += max(0.0, cost_usd)
            usage.tokens += max(0, tokens)
            usage.sandbox_cpu_s += max(0, sandbox_cpu_s)
            usage.browser_min += max(0, browser_min)
            usage.updated_at = utcnow()
            self._session.add(usage)
        await self._session.commit()
