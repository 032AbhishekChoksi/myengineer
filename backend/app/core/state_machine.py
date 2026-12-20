"""Persisted task state machine with validated transitions."""

from __future__ import annotations

from app.errors import ConflictError

TERMINAL_STATES: frozenset[str] = frozenset(
    {"completed", "completed_with_issues", "failed", "cancelled", "interrupted"}
)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"routing", "executing", "cancelled", "failed", "interrupted"}),
    "routing": frozenset(
        {
            "planning",
            "waiting_user",
            "executing",
            "summarizing",
            "completed",
            "failed",
            "cancelled",
            "interrupted",
        }
    ),
    "planning": frozenset(
        {
            "awaiting_plan_approval",
            "waiting_user",
            "executing",
            "failed",
            "cancelled",
            "interrupted",
        }
    ),
    "awaiting_plan_approval": frozenset(
        {"executing", "planning", "cancelled", "failed", "interrupted"}
    ),
    "executing": frozenset(
        {
            "waiting_user",
            "waiting_approval",
            "replanning",
            "summarizing",
            "completed",
            "completed_with_issues",
            "failed",
            "cancelled",
            "interrupted",
        }
    ),
    "waiting_user": frozenset(
        {"routing", "planning", "executing", "failed", "cancelled", "interrupted"}
    ),
    "waiting_approval": frozenset({"executing", "failed", "cancelled", "interrupted"}),
    "replanning": frozenset(
        {"executing", "awaiting_plan_approval", "failed", "cancelled", "interrupted"}
    ),
    "summarizing": frozenset(
        {"completed", "completed_with_issues", "failed", "cancelled", "interrupted"}
    ),
    "completed": frozenset(),
    "completed_with_issues": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "interrupted": frozenset(),
}


class InvalidStateTransitionError(ConflictError):
    """Raised when attempting an illegal task state transition."""

    def __init__(self, current: str, target: str) -> None:
        super().__init__(
            message=f"Illegal task state transition: '{current}' -> '{target}'",
            code="invalid_state_transition",
        )


def transition_state(current: str, target: str) -> str:
    """Validate and return the target state, or raise InvalidStateTransitionError."""
    if current == target:
        return target
    allowed = ALLOWED_TRANSITIONS.get(current)
    if allowed is None or target not in allowed:
        raise InvalidStateTransitionError(current, target)
    return target
