"""Integration tests for Phase 6 debug loop, process tools, and verification REST API."""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

from fastapi import FastAPI
from httpx import AsyncClient

from app.core.debug_loop import DebugConfig, run_debug_loop
from app.db.models import Task
from app.llm.gateway import LLMGateway
from app.llm.providers.fake_provider import FakeProvider, FakeTurn
from app.llm.types import ToolCall
from app.llm.usage import UsageService
from app.sandbox.fake_sandbox import FakeSandbox
from app.sandbox.policies import CommandPolicy
from app.sandbox.process_manager import SandboxProcessManager
from app.services.credential_service import CredentialService
from app.tools.base import ToolContext
from app.tools.registry import create_default_registry
from app.tools.verify_tools import (
    HttpCheckArgs,
    HttpCheckTool,
    ListProcessesArgs,
    ListProcessesTool,
    ReadProcessLogsArgs,
    ReadProcessLogsTool,
    StartProcessArgs,
    StartProcessTool,
    StopProcessArgs,
    StopProcessTool,
)
from app.verify.profile import detect_project_profile
from app.verify.runner import VerificationRunner


async def test_debug_loop_diagnosis_gate_patch_verify_and_exhaustion(
    app: FastAPI, client: AsyncClient
) -> None:
    proj = (await client.post("/api/projects", json={"name": "dbg-proj"})).json()
    project_id = uuid.UUID(proj["id"])
    ws = Path(proj["workspace_path"])
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (ws / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    (ws / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8"
    )
    async with app.state.session_factory() as session:
        t_row = Task(project_id=project_id, goal="Fix add", model="fake/fake-coding")
        session.add(t_row)
        await session.commit()
        task_id = t_row.id

    # 1. Scripted LLM tries edit_file BEFORE submit_diagnosis (rejected!), then diagnoses & patches
    fake = FakeProvider(
        responses=[
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="p0",
                        name="edit_file",
                        arguments={"path": "calc.py", "old_str": "a - b", "new_str": "a + b"},
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="d1",
                        name="submit_diagnosis",
                        arguments={
                            "symptoms": ["test_add failed: -1 != 5"],
                            "root_cause_hypotheses": [
                                {
                                    "id": "h1",
                                    "statement": "Subtraction used instead of addition",
                                    "evidence": "calc.py:2",
                                    "confidence": 0.95,
                                    "how_to_confirm": "Run pytest",
                                }
                            ],
                            "chosen": "h1",
                            "planned_change": "Replace a - b with a + b",
                            "risk": "low",
                        },
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="p1",
                        name="edit_file",
                        arguments={"path": "calc.py", "old_str": "a - b", "new_str": "a + b"},
                    )
                ]
            ),
            FakeTurn(
                tool_calls=[
                    ToolCall(
                        id="done1",
                        name="complete_step",
                        arguments={"summary": "Fixed add", "evidence": "pytest passed"},
                    )
                ]
            ),
        ]
    )
    app.state.provider_overrides = {"fake": fake}
    async with app.state.session_factory() as session:
        gateway = LLMGateway(
            settings=app.state.settings,
            registry=app.state.model_registry,
            credentials=CredentialService(session, app.state.settings, app.state.model_registry),
            usage_service=UsageService(session),
            provider_overrides={"fake": fake},
        )
        profile = detect_project_profile(ws)
        runner = VerificationRunner(artifacts_dir=app.state.settings.data_dir / "artifacts")

        async def _never_approve(_a: object) -> tuple[str, str | None]:
            return "approved", None

        outcome = await run_debug_loop(
            task_id=task_id,
            project_id=project_id,
            step_id="s1",
            goal="Fix add",
            model="fake/fake-coding",
            workspace_root=ws,
            profile=profile,
            session_factory=app.state.session_factory,
            gateway=gateway,
            sandbox=FakeSandbox(ws),
            registry=create_default_registry(),
            event_bus=app.state.event_bus,
            policy=CommandPolicy(),
            runner=runner,
            cancel_event=asyncio.Event(),
            wait_for_approval=_never_approve,  # type: ignore[arg-type]
            verify_command=f"{sys.executable} -m pytest -q",
            config=DebugConfig(max_attempts_per_failure=2, max_debug_steps_per_attempt=6),
        )
    assert outcome.fixed is True
    assert outcome.attempts_used == 1

    # Check persisted attempts & verifications via REST API
    r_att = await client.get(f"/api/tasks/{task_id}/attempts")
    assert r_att.status_code == 200 and len(r_att.json()) == 1
    assert r_att.json()[0]["outcome"] == "fixed"

    r_ver = await client.get(f"/api/tasks/{task_id}/verifications")
    assert r_ver.status_code == 200 and len(r_ver.json()) >= 1


async def test_debug_loop_exhaustion_produces_failure_report(
    app: FastAPI, client: AsyncClient
) -> None:
    proj = (await client.post("/api/projects", json={"name": "dbg-fail-proj"})).json()
    project_id = uuid.UUID(proj["id"])
    ws = Path(proj["workspace_path"])
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "test_fail.py").write_text(
        "def test_always_fails():\n    assert 1 == 2\n", encoding="utf-8"
    )
    async with app.state.session_factory() as session:
        t_row = Task(project_id=project_id, goal="Fix fail", model="fake/fake-coding")
        session.add(t_row)
        await session.commit()
        task_id = t_row.id

    # LLM never fixes the bug across max_attempts=2
    fake = FakeProvider(
        responses=[
            FakeTurn(text="I cannot fix it"),
            FakeTurn(text="Still cannot fix it"),
        ]
    )
    app.state.provider_overrides = {"fake": fake}
    async with app.state.session_factory() as session:
        gateway = LLMGateway(
            settings=app.state.settings,
            registry=app.state.model_registry,
            credentials=CredentialService(session, app.state.settings, app.state.model_registry),
            usage_service=UsageService(session),
            provider_overrides={"fake": fake},
        )

        async def _approve(_a: object) -> tuple[str, str | None]:
            return "approved", None

        outcome = await run_debug_loop(
            task_id=task_id,
            project_id=project_id,
            step_id="s1",
            goal="Fix fail",
            model="fake/fake-coding",
            workspace_root=ws,
            profile=detect_project_profile(ws),
            session_factory=app.state.session_factory,
            gateway=gateway,
            sandbox=FakeSandbox(ws),
            registry=create_default_registry(),
            event_bus=app.state.event_bus,
            policy=CommandPolicy(),
            runner=VerificationRunner(),
            cancel_event=asyncio.Event(),
            wait_for_approval=_approve,  # type: ignore[arg-type]
            verify_command=f"{sys.executable} -m pytest -q",
            config=DebugConfig(max_attempts_per_failure=2, max_debug_steps_per_attempt=3),
        )
    assert outcome.fixed is False
    assert outcome.failure_report is not None
    assert outcome.failure_report.attempts_used == 2

    r_rep = await client.get(f"/api/tasks/{task_id}/failure-report")
    assert r_rep.status_code == 200 and r_rep.json()["report"] is not None


async def test_process_manager_and_http_check_and_verify_api(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    proj = (await client.post("/api/projects", json={"name": "proc-proj"})).json()
    project_id = uuid.UUID(proj["id"])
    ws = Path(proj["workspace_path"])
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (ws / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    # Profile + overrides + manual verify API
    r_prof = await client.get(f"/api/projects/{project_id}/profile")
    assert r_prof.status_code == 200 and r_prof.json()["test_framework"] == "pytest"

    r_ov = await client.put(
        f"/api/projects/{project_id}/profile/overrides",
        json={
            "commands": {"test": [{"command": f"{sys.executable} -m pytest -q", "timeout_s": 30}]}
        },
    )
    assert r_ov.status_code == 200 and r_ov.json()["confidence"] == 1.0

    r_man = await client.post(f"/api/projects/{project_id}/verify", json={"kind": "test"})
    assert r_man.status_code == 200 and r_man.json()["status"] == "passed"

    # Background process + http_check
    pm = SandboxProcessManager(
        task_id=uuid.uuid4(), workspace_root=ws, event_bus=None, max_processes=2
    )
    ctx = ToolContext(
        sandbox=FakeSandbox(ws),
        workspace_root=ws,
        task_id=uuid.uuid4(),
        step=1,
        process_manager=pm,
    )
    srv_script = (
        "import http.server, socketserver; "
        "h = http.server.SimpleHTTPRequestHandler; "
        "s = socketserver.TCPServer(('127.0.0.1', 0), h); "
        "print(f'listening http://127.0.0.1:{s.server_address[1]}', flush=True); "
        "s.serve_forever()"
    )
    try:
        res_start = await StartProcessTool().run(
            StartProcessArgs(
                name="web",
                command=f'"{sys.executable}" -c "{srv_script}"',
                ready_pattern=r"listening http://127\.0\.0\.1:(\d+)",
                timeout_s=10,
            ),
            ctx,
        )
        assert not res_start.is_error
        port = res_start.metadata["port"]
        assert isinstance(port, int)

        res_chk = await HttpCheckTool().run(
            HttpCheckArgs(url=f"http://127.0.0.1:{port}/", expect_status=200), ctx
        )
        assert not res_chk.is_error

        res_bad = await HttpCheckTool().run(
            HttpCheckArgs(url="http://example.com/", expect_status=200), ctx
        )
        assert res_bad.is_error

        res_logs = await ReadProcessLogsTool().run(ReadProcessLogsArgs(name="web"), ctx)
        assert "listening" in res_logs.content

        res_list = await ListProcessesTool().run(ListProcessesArgs(), ctx)
        assert "web" in res_list.content
    finally:
        await StopProcessTool().run(StopProcessArgs(name="web"), ctx)
        await pm.stop_all()
