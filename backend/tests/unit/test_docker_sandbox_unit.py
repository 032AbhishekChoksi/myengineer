"""Unit tests for DockerSandbox (mocked Docker SDK), SandboxManager, and EventBus coalescing."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from unittest.mock import MagicMock

from docker.errors import NotFound

from app.config import Settings
from app.core.events import EventBus, TaskStartedEvent, ThoughtDeltaEvent, ToolOutputDeltaEvent
from app.db.models import Project, Task
from app.sandbox.docker_sandbox import DockerSandbox
from app.sandbox.manager import SandboxManager


async def test_docker_sandbox_hardened_run_and_exec_mocked(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    mock_container = MagicMock()
    mock_container.id = "cid-123"
    mock_container.status = "running"

    mock_client = MagicMock()
    mock_client.containers.get.side_effect = [
        NotFound("no"),
        mock_container,
        mock_container,
        mock_container,
    ]
    mock_client.containers.run.return_value = mock_container
    mock_client.api.exec_create.return_value = {"Id": "eid-1"}
    mock_client.api.exec_start.return_value = [(b"hello\n", None), (None, b"warn\n")]
    mock_client.api.exec_inspect.return_value = {"ExitCode": 0}

    sb = DockerSandbox(
        project_id=uuid.uuid4(),
        workspace_root=ws,
        docker_client=mock_client,
    )
    await sb.start()
    run_kwargs = mock_client.containers.run.call_args.kwargs
    assert run_kwargs["cap_drop"] == ["ALL"]
    assert run_kwargs["security_opt"] == ["no-new-privileges:true"]
    assert run_kwargs["read_only"] is True
    assert run_kwargs["network_disabled"] is True
    assert run_kwargs["user"] == "1000:1000"
    assert run_kwargs["privileged"] is False

    chunks: list[bytes] = []

    async def on_out(_stream: str, data: bytes) -> None:
        chunks.append(data)

    res = await sb.exec("echo hello", on_output=on_out)
    assert res.exit_code == 0
    assert "hello" in res.stdout
    assert "warn" in res.stderr
    assert b"hello\n" in chunks

    await sb.write_file("a.txt", b"data")
    assert await sb.read_file("a.txt") == b"data"
    assert await sb.health() is True

    await sb.stop(remove=True)
    mock_container.stop.assert_called_once()
    mock_container.remove.assert_called_once()


async def test_sandbox_manager_reap_idle_and_shutdown(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        sandbox_backend="fake",
        sandbox_idle_ttl_s=1,
    )
    mgr = SandboxManager(settings)
    pid = uuid.uuid4()
    sb = mgr.get_sandbox(pid, tmp_path / "ws")
    await sb.start()

    # Force last_used into the past
    mgr._last_used[pid] = 0.0
    reaped = await mgr.reap_idle()
    assert reaped == 1
    await mgr.shutdown()


async def test_event_bus_coalesces_thought_and_output_deltas(app: object) -> None:
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    proj_id = uuid.uuid4()
    task_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            Project(
                id=proj_id,
                name="coalesce-proj",
                description="",
                workspace_path="/tmp/c",  # noqa: S108
            )
        )
        session.add(
            Task(
                id=task_id,
                project_id=proj_id,
                goal="coalesce",
                status="running",
                model="fake/fake-coding",
            )
        )
        await session.commit()

    bus = EventBus(session_factory, coalesce_ms=30)
    await bus.emit(task_id, TaskStartedEvent(project_id=str(proj_id), goal="g", model="m"))
    for i in range(20):
        await bus.emit(task_id, ThoughtDeltaEvent(step=1, delta=f"t{i} "))
    for i in range(20):
        await bus.emit(
            task_id,
            ToolOutputDeltaEvent(step=1, tool_call_id="c1", stream="stdout", delta=f"o{i}\n"),
        )
    await asyncio.sleep(0.06)
    await bus.flush(task_id)

    events = await bus.get_events(task_id)
    # 40 delta emits coalesced into just 2 persisted delta events + 1 task_started = 3
    assert len(events) == 3
    assert events[1].type == "thought_delta"
    assert events[2].type == "tool_output_delta"
