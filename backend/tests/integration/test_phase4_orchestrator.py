"""Integration tests for Phase 4: orchestrated plan execution, replan, ask_user, approval."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from httpx import AsyncClient

from app.agents.planner import Plan, PlanStep
from app.agents.router import RouteDecision
from app.agents.summarizer import SummaryOutput
from app.llm.providers.fake_provider import FakeProvider, FakeTurn
from app.llm.types import ToolCall


async def _create_project(client: AsyncClient, name: str) -> dict[str, object]:
    r = await client.post("/api/projects", json={"name": name})
    assert r.status_code == 201
    return dict(r.json())


async def _wait_for_task_status(
    client: AsyncClient, task_id: str, targets: tuple[str, ...], timeout_s: float = 15.0
) -> dict[str, object]:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        r = await client.get(f"/api/tasks/{task_id}")
        assert r.status_code == 200
        data = dict(r.json())
        if data["status"] in targets or data["state"] in targets:
            return data
        await asyncio.sleep(0.05)
    raise TimeoutError(f"Task {task_id} did not reach {targets}")


async def test_orchestrated_build_replan_and_followup(app: object, client: AsyncClient) -> None:
    proj = await _create_project(client, "p4-orch")
    py = sys.executable

    route_build = json.dumps(
        RouteDecision(intent="build", confidence=0.95, rationale="New script").model_dump()
    )
    plan_v1 = json.dumps(
        Plan(
            goal="Build app.py",
            steps=[
                PlanStep(
                    id="s1",
                    title="Create app.py",
                    description="Write app.py",
                    kind="implement",
                    acceptance_criteria=["app.py exists"],
                ),
                PlanStep(
                    id="s2",
                    title="Verify app.py",
                    description="Run app.py",
                    kind="verify",
                    depends_on=["s1"],
                    acceptance_criteria=["python app.py exits 0"],
                ),
            ],
        ).model_dump()
    )
    plan_v2 = json.dumps(
        Plan(
            goal="Build app.py",
            steps=[
                PlanStep(
                    id="s1",
                    title="Create app.py",
                    description="Write app.py",
                    kind="implement",
                    acceptance_criteria=["app.py exists"],
                    status="done",
                ),
                PlanStep(
                    id="s2",
                    title="Verify app.py",
                    description="Run app.py",
                    kind="verify",
                    depends_on=["s1"],
                    acceptance_criteria=["python app.py exits 0"],
                ),
            ],
        ).model_dump()
    )
    summary_1 = json.dumps(
        SummaryOutput(
            final_summary="Created and verified app.py",
            project_brief="Python script app.py; run with python app.py",
        ).model_dump()
    )

    fake = FakeProvider(
        responses=[
            # 1. Router
            route_build,
            # 2. Planner v1
            plan_v1,
            # 3. Step s1: write_file + complete_step
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="w1",
                        name="write_file",
                        arguments={"path": "app.py", "content": "print('hello')\n"},
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="cs1",
                        name="complete_step",
                        arguments={"summary": "Wrote app.py", "evidence": "write_file ok"},
                    )
                ]
            ),
            # 4. Step s2: propose_plan_change -> triggers replan v2!
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="p1",
                        name="propose_plan_change",
                        arguments={"reason": "Verify differently", "suggestion": "Run directly"},
                    )
                ]
            ),
            # 5. Replan v2
            plan_v2,
            # 6. Revised s2: run_command + complete_step
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="rc1",
                        name="run_command",
                        arguments={"command": f'"{py}" app.py'},
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="cs2",
                        name="complete_step",
                        arguments={"summary": "Ran app.py", "evidence": "exit 0"},
                    )
                ]
            ),
            # 7. Summarizer
            summary_1,
        ]
    )
    app.state.provider_overrides = {"fake": fake}  # type: ignore[attr-defined]

    res = await client.post(
        f"/api/projects/{proj['id']}/messages?route=true",
        json={"content": "Create app.py and run it", "model": "fake/fake-coding"},
    )
    assert res.status_code == 201
    task_id = str(res.json()["task"]["id"])

    done = await _wait_for_task_status(client, task_id, ("completed", "failed"))
    assert done["status"] == "completed"
    assert done["plan_version"] == 2
    assert done["final_summary"] == "Created and verified app.py"

    # Check ProjectBrief updated
    brief_r = await client.get(f"/api/projects/{proj['id']}/brief")
    assert brief_r.status_code == 200
    assert "app.py" in brief_r.json()["brief_text"]

    # Check Plan history has 2 versions
    plan_r = await client.get(f"/api/tasks/{task_id}/plan")
    assert plan_r.status_code == 200
    assert len(plan_r.json()["history"]) == 2

    # Follow-up message links parent_task_id and routes to add_feature
    route_followup = json.dumps(
        RouteDecision(intent="add_feature", confidence=0.9, rationale="Follow-up").model_dump()
    )
    plan_followup = json.dumps(
        Plan(
            goal="Add greet()",
            steps=[
                PlanStep(
                    id="s1",
                    title="Edit app.py",
                    description="Add greet",
                    kind="implement",
                    acceptance_criteria=["greet exists"],
                ),
                PlanStep(
                    id="s2",
                    title="Verify",
                    description="Run",
                    kind="verify",
                    depends_on=["s1"],
                ),
            ],
        ).model_dump()
    )
    fake2 = FakeProvider(
        responses=[
            route_followup,
            plan_followup,
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="e1",
                        name="edit_file",
                        arguments={
                            "path": "app.py",
                            "old_str": "print('hello')",
                            "new_str": "print('hello world')",
                        },
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="cs3",
                        name="complete_step",
                        arguments={"summary": "Edited", "evidence": "edit ok"},
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(id="rc2", name="run_command", arguments={"command": f'"{py}" app.py'})
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="cs4",
                        name="complete_step",
                        arguments={"summary": "Verified", "evidence": "exit 0"},
                    )
                ]
            ),
            json.dumps(
                SummaryOutput(
                    final_summary="Updated greeting",
                    project_brief="Python script app.py with hello world",
                ).model_dump()
            ),
        ]
    )
    app.state.provider_overrides = {"fake": fake2}  # type: ignore[attr-defined]
    res2 = await client.post(
        f"/api/projects/{proj['id']}/messages?route=true",
        json={"content": "Now update it to print hello world", "model": "fake/fake-coding"},
    )
    assert res2.status_code == 201
    t2_id = str(res2.json()["task"]["id"])
    assert res2.json()["task"]["parent_task_id"] == task_id
    done2 = await _wait_for_task_status(client, t2_id, ("completed", "failed"))
    assert done2["status"] == "completed"
    assert (Path(str(proj["workspace_path"])) / "app.py").read_text(
        encoding="utf-8"
    ).strip() == "print('hello world')"


async def test_plan_approval_edit_ask_user_and_user_notes(app: object, client: AsyncClient) -> None:
    proj = await _create_project(client, "p4-approval")
    # Enable require_approval
    set_r = await client.patch(
        f"/api/projects/{proj['id']}/settings",
        json={"plan_review_mode": "require_approval"},
    )
    assert set_r.status_code == 200
    assert set_r.json()["settings_json"]["plan_review_mode"] == "require_approval"

    route_build = json.dumps(
        RouteDecision(intent="build", confidence=0.9, rationale="Build").model_dump()
    )
    plan_v1 = json.dumps(
        Plan(
            goal="Build",
            steps=[
                PlanStep(
                    id="s1",
                    title="Initial step",
                    description="Do",
                    kind="implement",
                    acceptance_criteria=["ok"],
                ),
                PlanStep(
                    id="s2", title="Verify", description="Run", kind="verify", depends_on=["s1"]
                ),
            ],
        ).model_dump()
    )

    fake = FakeProvider(
        responses=[
            route_build,
            plan_v1,
            # Step s1 asks user a question, then completes
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="ask1",
                        name="ask_user",
                        arguments={"question": "Which filename?", "options": ["a.txt", "b.txt"]},
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="wf1",
                        name="write_file",
                        arguments={"path": "a.txt", "content": "hi"},
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="cs1",
                        name="complete_step",
                        arguments={"summary": "Wrote a.txt", "evidence": "write_file ok"},
                    )
                ]
            ),
            # Step s2 completes
            FakeTurn(
                tool_calls=[ToolCall(id="rf1", name="read_file", arguments={"path": "a.txt"})]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="cs2",
                        name="complete_step",
                        arguments={"summary": "Verified a.txt", "evidence": "read_file ok"},
                    )
                ]
            ),
            json.dumps(
                SummaryOutput(final_summary="All done", project_brief="a.txt project").model_dump()
            ),
        ]
    )
    app.state.provider_overrides = {"fake": fake}  # type: ignore[attr-defined]

    r = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={"goal": "Create file", "model": "fake/fake-coding", "orchestrated": True},
    )
    assert r.status_code == 202
    task_id = str(r.json()["id"])

    # Wait for awaiting_plan_approval
    await _wait_for_task_status(client, task_id, ("awaiting_plan_approval",))

    # User edits plan (creates v2)
    edit_r = await client.put(
        f"/api/tasks/{task_id}/plan",
        json={
            "steps": [
                {
                    "id": "s1",
                    "title": "Edited step 1",
                    "description": "Write file",
                    "kind": "implement",
                    "acceptance_criteria": ["file exists"],
                    "depends_on": [],
                    "complexity": "low",
                    "status": "pending",
                },
                {
                    "id": "s2",
                    "title": "Verify file",
                    "description": "Read file",
                    "kind": "verify",
                    "acceptance_criteria": ["readable"],
                    "depends_on": ["s1"],
                    "complexity": "low",
                    "status": "pending",
                },
            ]
        },
    )
    assert edit_r.status_code == 200
    assert edit_r.json()["version"] == 2
    assert edit_r.json()["created_by"] == "user"

    # Queue a mid-task user note before approving
    note_r = await client.post(
        f"/api/tasks/{task_id}/notes",
        json={"content": "Remember to keep it simple"},
    )
    assert note_r.status_code == 200

    # Approve plan
    app_r = await client.post(f"/api/tasks/{task_id}/plan/approve", json={"approved": True})
    assert app_r.status_code == 200

    # Wait for waiting_user (ask_user)
    t_wait = await _wait_for_task_status(client, task_id, ("waiting_user",))
    clars = t_wait["pending_clarifications"]
    assert isinstance(clars, list) and len(clars) == 1
    cid = clars[0]["id"]

    ans_r = await client.post(
        f"/api/tasks/{task_id}/clarifications/{cid}",
        json={"answer": "a.txt"},
    )
    assert ans_r.status_code == 200

    done = await _wait_for_task_status(client, task_id, ("completed", "failed"))
    assert done["status"] == "completed"

    events = (await client.get(f"/api/tasks/{task_id}/events")).json()
    assert any(e["type"] == "user_note_delivered" for e in events)
    assert any(e["type"] == "clarification_answered" for e in events)
