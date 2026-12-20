"""Unit tests for Phase 4 state machine, plan validator (>=25 cases), router, and plan tools."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from app.agents.base import TaskContext
from app.agents.planner import Plan, PlanStep, build_repo_map, validate_plan
from app.agents.router import RouteDecision, RouterAgent
from app.core.events import EventBus
from app.core.state_machine import (
    ALLOWED_TRANSITIONS,
    InvalidStateTransitionError,
    transition_state,
)
from app.llm.gateway import LLMGateway
from app.llm.providers.fake_provider import FakeProvider
from app.llm.registry import ModelRegistry
from app.sandbox.fake_sandbox import FakeSandbox
from app.tools.base import ToolContext
from app.tools.plan_tools import (
    CompleteStepArgs,
    CompleteStepTool,
    ProposePlanChangeArgs,
    ProposePlanChangeTool,
)


def test_state_machine_all_legal_and_illegal_transitions() -> None:
    all_states = set(ALLOWED_TRANSITIONS.keys())
    for src, targets in ALLOWED_TRANSITIONS.items():
        # Self-transition is a no-op
        assert transition_state(src, src) == src
        for dst in targets:
            assert transition_state(src, dst) == dst
        for bad in all_states - targets - {src}:
            with pytest.raises(InvalidStateTransitionError):
                transition_state(src, bad)

    with pytest.raises(InvalidStateTransitionError):
        transition_state("unknown_state", "running")


def _step(
    sid: str,
    kind: str = "implement",
    deps: list[str] | None = None,
    ac: list[str] | None = None,
) -> PlanStep:
    return PlanStep(
        id=sid,
        title=f"Step {sid}",
        description=f"Do {sid}",
        kind=kind,  # type: ignore[arg-type]
        depends_on=deps or [],
        acceptance_criteria=ac
        if ac is not None
        else (["check passes"] if kind == "implement" else []),
    )


PLAN_CASES: list[tuple[str, Plan, str, int, int, bool]] = [
    (
        "valid_build",
        Plan(goal="g", steps=[_step("s1"), _step("s2", "verify", ["s1"])]),
        "build",
        2,
        12,
        True,
    ),
    (
        "valid_single_verify",
        Plan(goal="g", steps=[_step("s1", "verify")]),
        "run_or_test",
        1,
        6,
        True,
    ),
    (
        "valid_diamond_dag",
        Plan(
            goal="g",
            steps=[
                _step("s1"),
                _step("s2", "implement", ["s1"]),
                _step("s3", "implement", ["s1"]),
                _step("s4", "verify", ["s2", "s3"]),
            ],
        ),
        "build",
        2,
        12,
        True,
    ),
    ("empty_steps", Plan(goal="g", steps=[]), "build", 1, 12, False),
    ("too_few_steps", Plan(goal="g", steps=[_step("s1", "verify")]), "build", 2, 12, False),
    (
        "too_many_steps",
        Plan(goal="g", steps=[_step("s1"), _step("s2"), _step("s3", "verify")]),
        "build",
        1,
        2,
        False,
    ),
    (
        "empty_step_id",
        Plan(goal="g", steps=[_step(""), _step("s2", "verify")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "duplicate_step_id",
        Plan(goal="g", steps=[_step("s1"), _step("s1", "verify")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "self_dependency",
        Plan(goal="g", steps=[_step("s1", "implement", ["s1"]), _step("s2", "verify")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "dangling_dep",
        Plan(goal="g", steps=[_step("s1", "implement", ["missing"]), _step("s2", "verify")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "two_node_cycle",
        Plan(goal="g", steps=[_step("s1", "implement", ["s2"]), _step("s2", "verify", ["s1"])]),
        "build",
        1,
        12,
        False,
    ),
    (
        "three_node_cycle",
        Plan(
            goal="g",
            steps=[
                _step("s1", "implement", ["s3"]),
                _step("s2", "implement", ["s1"]),
                _step("s3", "verify", ["s2"]),
            ],
        ),
        "build",
        1,
        12,
        False,
    ),
    (
        "implement_missing_ac",
        Plan(goal="g", steps=[_step("s1", "implement", ac=[]), _step("s2", "verify")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "implement_blank_ac",
        Plan(goal="g", steps=[_step("s1", "implement", ac=["   "]), _step("s2", "verify")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "build_missing_verify",
        Plan(goal="g", steps=[_step("s1"), _step("s2")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "add_feature_missing_verify",
        Plan(goal="g", steps=[_step("s1"), _step("s2")]),
        "add_feature",
        1,
        12,
        False,
    ),
    (
        "fix_bug_without_verify_allowed",
        Plan(goal="g", steps=[_step("s1"), _step("s2", "explain", ["s1"])]),
        "fix_bug",
        1,
        12,
        True,
    ),
    (
        "research_plan_valid",
        Plan(goal="g", steps=[_step("s1", "research"), _step("s2", "explain", ["s1"])]),
        "research",
        1,
        6,
        True,
    ),
    (
        "dangling_in_verify",
        Plan(goal="g", steps=[_step("s1"), _step("s2", "verify", ["s99"])]),
        "build",
        1,
        12,
        False,
    ),
    (
        "whitespace_id",
        Plan(goal="g", steps=[_step("   "), _step("s2", "verify")]),
        "build",
        1,
        12,
        False,
    ),
    (
        "valid_with_research_and_verify",
        Plan(
            goal="g",
            steps=[
                _step("s1", "research"),
                _step("s2", "implement", ["s1"]),
                _step("s3", "verify", ["s2"]),
            ],
        ),
        "build",
        2,
        12,
        True,
    ),
    (
        "max_steps_exact_boundary",
        Plan(goal="g", steps=[_step("s1"), _step("s2"), _step("s3", "verify")]),
        "build",
        3,
        3,
        True,
    ),
    (
        "oversized_by_one",
        Plan(goal="g", steps=[_step("s1"), _step("s2"), _step("s3"), _step("s4", "verify")]),
        "build",
        1,
        3,
        False,
    ),
    (
        "partial_cycle_with_root",
        Plan(
            goal="g",
            steps=[
                _step("s1"),
                _step("s2", "implement", ["s1", "s3"]),
                _step("s3", "verify", ["s2"]),
            ],
        ),
        "build",
        1,
        12,
        False,
    ),
    (
        "add_feature_valid",
        Plan(goal="g", steps=[_step("s1"), _step("s2", "verify", ["s1"])]),
        "add_feature",
        2,
        12,
        True,
    ),
]


@pytest.mark.parametrize(("name", "plan", "intent", "min_s", "max_s", "valid"), PLAN_CASES)
def test_validate_plan_cases(
    name: str, plan: Plan, intent: str, min_s: int, max_s: int, valid: bool
) -> None:
    assert len(PLAN_CASES) >= 25
    errs = validate_plan(plan, intent=intent, min_steps=min_s, max_steps=max_s)
    if valid:
        assert errs == [], f"{name} unexpected errors: {errs}"
    else:
        assert len(errs) > 0, f"{name} expected validation errors"


async def test_router_short_circuit_and_guardrails(app: object, tmp_path: Path) -> None:
    ws = tmp_path / "empty_ws"
    ws.mkdir()

    fake = FakeProvider(
        responses=[
            json.dumps(
                RouteDecision(
                    intent="fix_bug",
                    confidence=0.9,
                    needs_clarification=False,
                    requires_plan=True,
                    needs_research=False,
                    rationale="Looks like a bug fix",
                ).model_dump()
            ),
            json.dumps(
                RouteDecision(
                    intent="build",
                    confidence=0.35,
                    needs_clarification=False,
                    requires_plan=True,
                    needs_research=False,
                    rationale="Unclear",
                ).model_dump()
            ),
        ]
    )
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    bus: EventBus = app.state.event_bus  # type: ignore[attr-defined]
    from unittest.mock import AsyncMock, MagicMock

    from app.db.models import Project, Task

    proj_id = uuid.uuid4()
    t1_id = uuid.uuid4()
    t2_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            Project(
                id=proj_id,
                name="router-unit",
                description="",
                workspace_path=str(ws),
            )
        )
        for tid in (t1_id, t2_id):
            session.add(
                Task(
                    id=tid,
                    project_id=proj_id,
                    goal="g",
                    status="running",
                    model="fake/fake-coding",
                )
            )
        await session.commit()

    usage = MagicMock()
    usage.record = AsyncMock()
    creds = MagicMock()
    creds.get_model_roles = AsyncMock(return_value={})
    gw = LLMGateway(
        settings=app.state.settings,  # type: ignore[attr-defined]
        registry=ModelRegistry(),
        credentials=creds,
        usage_service=usage,
        provider_overrides={"fake": fake},
    )

    router = RouterAgent(confidence_threshold=0.55)
    # 1. Greeting short-circuits without calling LLM
    ctx_hi = TaskContext(
        task_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        goal="hello!",
        workspace_root=ws,
        gateway=gw,
        event_bus=bus,
    )
    hi_res = await router.route(ctx_hi)
    assert hi_res.output.intent == "chat"
    assert len(fake.calls) == 0

    # 2. Empty workspace downgrades fix_bug -> build and resolves tool_allowlist
    ctx_fix = TaskContext(
        task_id=t1_id,
        project_id=proj_id,
        goal="fix the failing test",
        workspace_root=ws,
        gateway=gw,
        event_bus=bus,
    )
    fix_res = await router.route(ctx_fix)
    assert fix_res.output.intent == "build"
    assert "write_file" in fix_res.output.tool_allowlist

    # 3. Low confidence forces clarification
    ctx_low = TaskContext(
        task_id=t2_id,
        project_id=proj_id,
        goal="do the thing",
        workspace_root=ws,
        gateway=gw,
        event_bus=bus,
    )
    low_res = await router.route(ctx_low)
    assert low_res.output.needs_clarification is True
    assert low_res.output.clarifying_question is not None


async def test_complete_step_requires_verification_evidence(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "mod.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    rmap = build_repo_map(ws)
    assert "mod.py [alpha]" in rmap

    ctx = ToolContext(
        sandbox=FakeSandbox(ws),
        workspace_root=ws,
        task_id=uuid.uuid4(),
        requires_verification=True,
        verified_actions=[],
    )
    res_fail = await CompleteStepTool().run(
        CompleteStepArgs(summary="Done", evidence="I wrote it"), ctx
    )
    assert res_fail.is_error is True

    ctx.verified_actions.append("run_command:ok")
    res_ok = await CompleteStepTool().run(
        CompleteStepArgs(summary="Done", evidence="pytest exited 0"), ctx
    )
    assert res_ok.is_error is False

    prop_res = await ProposePlanChangeTool().run(
        ProposePlanChangeArgs(reason="Need extra step", suggestion="Add migration"), ctx
    )
    assert prop_res.metadata["plan_change_proposed"] is True
