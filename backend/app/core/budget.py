"""Execution budget definitions and runtime enforcement."""

from __future__ import annotations

import time

from pydantic import BaseModel, Field


class TaskBudgets(BaseModel):
    """Configurable resource limits for a single agent task."""

    max_steps: int = Field(default=40, ge=1, le=500)
    max_tokens: int | None = Field(default=None, ge=1)
    max_cost_usd: float | None = Field(default=None, gt=0.0)
    max_wall_clock_s: int | None = Field(default=None, ge=1)
    max_consecutive_errors: int = Field(default=5, ge=1, le=50)


class BudgetCheckResult(BaseModel):
    """Outcome of checking current task metrics against TaskBudgets."""

    exceeded: bool = False
    reason: str | None = None
    warning: str | None = None
    metric: str | None = None
    current: float = 0.0
    limit: float = 0.0


class BudgetTracker:
    """Tracks steps, tokens, cost, wall-clock time, and consecutive errors."""

    def __init__(self, budgets: TaskBudgets) -> None:
        self.budgets = budgets
        self.started_at = time.monotonic()
        self.steps = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.consecutive_errors = 0
        self._warned_metrics: set[str] = set()

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self.started_at

    def record_usage(self, input_tokens: int, output_tokens: int, cost_usd: float) -> None:
        self.input_tokens += max(0, input_tokens)
        self.output_tokens += max(0, output_tokens)
        self.cost_usd += max(0.0, cost_usd)

    def check(self) -> BudgetCheckResult:
        """Return exceeded=True if any hard budget limit is reached."""
        if self.steps >= self.budgets.max_steps:
            return BudgetCheckResult(
                exceeded=True,
                metric="max_steps",
                current=float(self.steps),
                limit=float(self.budgets.max_steps),
                reason=f"Step budget exceeded ({self.steps}/{self.budgets.max_steps})",
            )

        if self.budgets.max_tokens is not None and self.total_tokens >= self.budgets.max_tokens:
            return BudgetCheckResult(
                exceeded=True,
                metric="max_tokens",
                current=float(self.total_tokens),
                limit=float(self.budgets.max_tokens),
                reason=(f"Token budget exceeded ({self.total_tokens}/{self.budgets.max_tokens})"),
            )

        if self.budgets.max_cost_usd is not None and self.cost_usd >= self.budgets.max_cost_usd:
            return BudgetCheckResult(
                exceeded=True,
                metric="max_cost_usd",
                current=self.cost_usd,
                limit=self.budgets.max_cost_usd,
                reason=(
                    f"Cost budget exceeded (${self.cost_usd:.4f}/${self.budgets.max_cost_usd:.4f})"
                ),
            )

        if (
            self.budgets.max_wall_clock_s is not None
            and self.elapsed_s >= self.budgets.max_wall_clock_s
        ):
            return BudgetCheckResult(
                exceeded=True,
                metric="max_wall_clock_s",
                current=self.elapsed_s,
                limit=float(self.budgets.max_wall_clock_s),
                reason=(
                    f"Wall-clock budget exceeded "
                    f"({int(self.elapsed_s)}s/{self.budgets.max_wall_clock_s}s)"
                ),
            )

        if self.consecutive_errors >= self.budgets.max_consecutive_errors:
            return BudgetCheckResult(
                exceeded=True,
                metric="max_consecutive_errors",
                current=float(self.consecutive_errors),
                limit=float(self.budgets.max_consecutive_errors),
                reason=(
                    f"Consecutive error limit reached "
                    f"({self.consecutive_errors}/{self.budgets.max_consecutive_errors})"
                ),
            )

        # Soft warning at 80% of step budget
        if (
            "max_steps" not in self._warned_metrics
            and self.budgets.max_steps >= 5
            and self.steps >= int(self.budgets.max_steps * 0.8)
        ):
            self._warned_metrics.add("max_steps")
            return BudgetCheckResult(
                exceeded=False,
                metric="max_steps",
                current=float(self.steps),
                limit=float(self.budgets.max_steps),
                warning=f"Approaching step budget ({self.steps}/{self.budgets.max_steps})",
            )

        return BudgetCheckResult(exceeded=False)
