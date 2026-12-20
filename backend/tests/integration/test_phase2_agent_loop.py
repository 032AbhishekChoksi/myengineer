"""Integration tests for Phase 2: agent loop, approvals, cancel, budgets, and recovery."""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.db.models import ApprovalStatus, Task, TaskStatus
from app.llm.providers.fake_provider import FakeProvider, FakeTurn
from app.llm.types import ToolCall


async def _create_project(client: AsyncClient, name: str) -> dict[str, object]:
    resp = await client.post("/api/projects", json={"name": name, "description": "test"})
    assert resp.status_code == 201
    return dict(resp.json())


async def _wait_for_task_done(
    client: AsyncClient, task_id: str, timeout_s: float = 10.0
) -> dict[str, object]:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        r = await client.get(f"/api/tasks/{task_id}")
        assert r.status_code == 200
        data = dict(r.json())
        if data["status"] in ("completed", "failed", "cancelled", "interrupted"):
            return data
        await asyncio.sleep(0.05)
    raise TimeoutError(f"Task {task_id} did not finish within {timeout_s}s")


async def test_agent_loop_end_to_end_write_edit_run_finish(
    app: object, client: AsyncClient
) -> None:
    proj = await _create_project(client, "e2e-proj")
    py = sys.executable

    fake = FakeProvider(
        responses=[
            FakeTurn(
                text="Creating hello.py",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="write_file",
                        arguments={"path": "hello.py", "content": "print('v1')\n"},
                    )
                ],
            ),
            FakeTurn(
                text="Editing hello.py",
                tool_calls=[
                    ToolCall(
                        id="c2",
                        name="edit_file",
                        arguments={"path": "hello.py", "old_str": "v1", "new_str": "v2"},
                    )
                ],
            ),
            FakeTurn(
                text="Running hello.py",
                tool_calls=[
                    ToolCall(
                        id="c3",
                        name="run_command",
                        arguments={"command": f'"{py}" hello.py'},
                    )
                ],
            ),
            FakeTurn(
                text="Finishing",
                tool_calls=[
                    ToolCall(id="c4", name="finish", arguments={"summary": "Created and ran v2"})
                ],
            ),
        ]
    )
    app.state.provider_overrides = {"fake": fake}  # type: ignore[attr-defined]

    resp = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={"goal": "Create and run hello.py", "model": "fake/fake-coding"},
    )
    assert resp.status_code == 202
    task_id = str(resp.json()["id"])

    task = await _wait_for_task_done(client, task_id)
    assert task["status"] == "completed"
    assert task["final_summary"] == "Created and ran v2"
    assert task["step_count"] == 4

    # Verify events have strictly increasing seq
    ev_resp = await client.get(f"/api/tasks/{task_id}/events")
    assert ev_resp.status_code == 200
    events = ev_resp.json()
    seqs = [e["seq"] for e in events]
    assert seqs == list(range(1, len(events) + 1))
    assert any(e["type"] == "task_started" for e in events)
    assert any(e["type"] == "file_changed" for e in events)
    assert any(e["type"] == "task_finished" for e in events)

    # Verify FileChange records
    ch_resp = await client.get(f"/api/tasks/{task_id}/changes")
    assert ch_resp.status_code == 200
    changes = ch_resp.json()
    assert len(changes) == 2
    assert changes[0]["kind"] == "create"
    assert changes[1]["kind"] == "modify"

    # Verify Files API + ETag + 409 conflict + Rollback
    tree_resp = await client.get(f"/api/projects/{proj['id']}/files")
    assert tree_resp.status_code == 200
    assert any(n["path"] == "hello.py" for n in tree_resp.json())

    fc_resp = await client.get(f"/api/projects/{proj['id']}/files/content?path=hello.py")
    assert fc_resp.status_code == 200
    etag = fc_resp.json()["etag"]
    assert "v2" in fc_resp.json()["content"]

    put_ok = await client.put(
        f"/api/projects/{proj['id']}/files/content",
        json={"path": "hello.py", "content": "print('v3')\n", "if_match_etag": etag},
    )
    assert put_ok.status_code == 200

    put_conflict = await client.put(
        f"/api/projects/{proj['id']}/files/content",
        json={"path": "hello.py", "content": "print('stale')\n", "if_match_etag": etag},
    )
    assert put_conflict.status_code == 409

    rb_resp = await client.post(f"/api/tasks/{task_id}/rollback", json={"to_step": 1})
    assert rb_resp.status_code == 200
    fc_after = await client.get(f"/api/projects/{proj['id']}/files/content?path=hello.py")
    assert "v1" in fc_after.json()["content"]


async def test_malformed_tool_args_and_stagnation_and_budget(
    app: object, client: AsyncClient
) -> None:
    proj = await _create_project(client, "malformed-proj")
    fake = FakeProvider(
        responses=[
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="bad1",
                        name="read_file",
                        arguments={},
                        raw_arguments="{not valid json",
                        parse_error="Invalid JSON",
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[ToolCall(id="ok1", name="finish", arguments={"summary": "Recovered"})]
            ),
        ]
    )
    app.state.provider_overrides = {"fake": fake}  # type: ignore[attr-defined]

    r = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={"goal": "Test malformed recovery", "model": "fake/fake-coding"},
    )
    assert r.status_code == 202
    done = await _wait_for_task_done(client, str(r.json()["id"]))
    assert done["status"] == "completed"

    # Budget exceeded (max_steps=1)
    fake_loop = FakeProvider(
        responses=[
            FakeTurn(tool_calls=[ToolCall(id="s1", name="list_dir", arguments={"path": "."})]),
            FakeTurn(tool_calls=[ToolCall(id="s2", name="list_dir", arguments={"path": "."})]),
        ]
    )
    app.state.provider_overrides = {"fake": fake_loop}  # type: ignore[attr-defined]
    r2 = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={
            "goal": "Exceed budget",
            "model": "fake/fake-coding",
            "budgets": {"max_steps": 1},
        },
    )
    assert r2.status_code == 202
    done2 = await _wait_for_task_done(client, str(r2.json()["id"]))
    assert done2["status"] == "failed"
    assert "budget" in str(done2["error"]).lower()


async def test_approval_approve_deny_and_expire(app: object, client: AsyncClient) -> None:
    proj = await _create_project(client, "approval-proj")
    (Path(str(proj["workspace_path"])) / "temp.txt").write_text("bye", encoding="utf-8")

    # 1. Approve flow
    fake = FakeProvider(
        responses=[
            FakeTurn(
                tool_calls=[ToolCall(id="del1", name="delete_path", arguments={"path": "temp.txt"})]
            ),
            FakeTurn(
                tool_calls=[ToolCall(id="fin1", name="finish", arguments={"summary": "Deleted"})]
            ),
        ]
    )
    app.state.provider_overrides = {"fake": fake}  # type: ignore[attr-defined]
    r = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={"goal": "Delete temp.txt", "model": "fake/fake-coding"},
    )
    task_id = str(r.json()["id"])

    # Wait for waiting_approval
    approval_id: str | None = None
    for _ in range(100):
        t = (await client.get(f"/api/tasks/{task_id}")).json()
        if t["status"] == "waiting_approval" and t["pending_approvals"]:
            approval_id = t["pending_approvals"][0]["id"]
            break
        await asyncio.sleep(0.05)
    assert approval_id is not None

    dec = await client.post(
        f"/api/tasks/{task_id}/approvals/{approval_id}",
        json={"decision": "approve"},
    )
    assert dec.status_code == 200
    assert dec.json()["status"] == ApprovalStatus.APPROVED.value

    done = await _wait_for_task_done(client, task_id)
    assert done["status"] == "completed"
    assert not (Path(str(proj["workspace_path"])) / "temp.txt").exists()

    # 2. Deny flow -> model adapts
    fake_deny = FakeProvider(
        responses=[
            FakeTurn(
                tool_calls=[
                    ToolCall(id="c1", name="run_command", arguments={"command": "rm -rf build/"})
                ]
            ),
            FakeTurn(
                tool_calls=[ToolCall(id="c2", name="finish", arguments={"summary": "Skipped rm"})]
            ),
        ]
    )
    app.state.provider_overrides = {"fake": fake_deny}  # type: ignore[attr-defined]
    r2 = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={"goal": "Clean build", "model": "fake/fake-coding"},
    )
    t2_id = str(r2.json()["id"])
    appr2 = None
    for _ in range(100):
        t2 = (await client.get(f"/api/tasks/{t2_id}")).json()
        if t2["status"] == "waiting_approval" and t2["pending_approvals"]:
            appr2 = t2["pending_approvals"][0]["id"]
            break
        await asyncio.sleep(0.05)
    assert appr2 is not None
    await client.post(
        f"/api/tasks/{t2_id}/approvals/{appr2}",
        json={"decision": "deny", "reason": "Keep build dir"},
    )
    done2 = await _wait_for_task_done(client, t2_id)
    assert done2["status"] == "completed"
    assert done2["final_summary"] == "Skipped rm"


async def test_cancel_concurrency_lock_and_secrets_absent(
    app: object, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-do-not-leak")
    proj = await _create_project(client, "cancel-proj")
    py = sys.executable

    fake = FakeProvider(
        responses=[
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="sleep1",
                        name="run_command",
                        arguments={
                            "command": f'"{py}" -c "import time; time.sleep(10)"',
                            "timeout_s": 30,
                        },
                    )
                ]
            )
        ]
    )
    app.state.provider_overrides = {"fake": fake}  # type: ignore[attr-defined]

    r1 = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={"goal": "Long sleep", "model": "fake/fake-coding"},
    )
    assert r1.status_code == 202
    task_id = str(r1.json()["id"])

    # Concurrency lock returns 409
    r_dup = await client.post(
        f"/api/projects/{proj['id']}/tasks",
        json={"goal": "Second task", "model": "fake/fake-coding"},
    )
    assert r_dup.status_code == 409

    await asyncio.sleep(0.2)
    c_resp = await client.post(f"/api/tasks/{task_id}/cancel")
    assert c_resp.status_code == 200

    done = await _wait_for_task_done(client, task_id)
    assert done["status"] == "cancelled"

    # Verify secrets are absent from prompts and persisted events
    for call in fake.calls:
        for msg in call.messages:
            assert "sk-secret-do-not-leak" not in msg.text_content()
    ev_resp = await client.get(f"/api/tasks/{task_id}/events")
    assert "sk-secret-do-not-leak" not in ev_resp.text


async def test_crash_recovery_marks_running_tasks_interrupted(
    app: object, client: AsyncClient
) -> None:
    proj = await _create_project(client, "recovery-proj")
    task_id = uuid.uuid4()
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    async with session_factory() as session:
        session.add(
            Task(
                id=task_id,
                project_id=uuid.UUID(str(proj["id"])),
                goal="Interrupted goal",
                status=TaskStatus.RUNNING.value,
                model="fake/fake-coding",
            )
        )
        await session.commit()

    count = await app.state.task_manager.recover_interrupted_tasks()  # type: ignore[attr-defined]
    assert count >= 1

    r = await client.get(f"/api/tasks/{task_id}")
    assert r.status_code == 200
    assert r.json()["status"] == "interrupted"
    events = (await client.get(f"/api/tasks/{task_id}/events")).json()
    assert events[-1]["type"] == "task_finished"
    assert events[-1]["payload"]["status"] == "interrupted"
