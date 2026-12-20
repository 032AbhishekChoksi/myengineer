"""Integration tests for Phase 3.1 WebSocket streaming, replay-then-live race, and origin check."""

from __future__ import annotations

import json
import uuid

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.events import EventBus, TaskStartedEvent, ThoughtDeltaEvent, ToolCallStartedEvent
from app.db.models import Project, Task, TaskStatus
from app.main import create_app


def test_ws_replay_then_live_no_gaps_no_dupes_and_origin_check(
    test_settings: object,
) -> None:
    from sqlalchemy.ext.asyncio import AsyncEngine
    from sqlmodel import SQLModel

    from app.config import Settings

    assert isinstance(test_settings, Settings)
    application = create_app(test_settings)
    engine: AsyncEngine = application.state.engine

    async def _setup() -> tuple[uuid.UUID, uuid.UUID]:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

        proj_id = uuid.uuid4()
        task_id = uuid.uuid4()
        async with application.state.session_factory() as session:
            session.add(
                Project(
                    id=proj_id,
                    name="ws-proj",
                    description="ws",
                    workspace_path=str(test_settings.workspaces_dir / str(proj_id)),
                )
            )
            session.add(
                Task(
                    id=task_id,
                    project_id=proj_id,
                    goal="ws test",
                    status=TaskStatus.RUNNING.value,
                    model="fake/fake-coding",
                )
            )
            await session.commit()

        bus: EventBus = application.state.event_bus
        await bus.emit(
            task_id,
            TaskStartedEvent(project_id=str(proj_id), goal="ws test", model="fake/fake-coding"),
        )
        await bus.emit(task_id, ThoughtDeltaEvent(step=1, delta="Thinking..."))
        await bus.flush(task_id)
        return proj_id, task_id

    with TestClient(application) as client:
        assert client.portal is not None
        proj_id, task_id = client.portal.call(_setup)

        # 1. Disallowed Origin rejected
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                f"/api/ws/tasks/{task_id}",
                headers={"Origin": "http://evil.example"},
            ):
                pass

        # 2. Replay (seq 1, 2) then live (seq 3) with no gaps or dupes
        with client.websocket_connect(
            f"/api/ws/tasks/{task_id}?after_seq=0",
            headers={"Origin": "http://localhost:5173"},
        ) as ws:
            f1 = json.loads(ws.receive_text())
            f2 = json.loads(ws.receive_text())
            assert f1["v"] == 1
            assert f1["seq"] == 1
            assert f2["seq"] == 2

            # Emit live event while connected
            bus: EventBus = application.state.event_bus
            client.portal.call(
                bus.emit,
                task_id,
                ToolCallStartedEvent(
                    step=1, tool_call_id="tc1", tool_name="list_dir", args={"path": "."}
                ),
            )
            f3 = json.loads(ws.receive_text())
            assert f3["seq"] == 3
            assert f3["type"] == "tool_call_started"

        # 3. Resume from after_seq=2 receives only seq 3
        with client.websocket_connect(
            f"/api/ws/tasks/{task_id}?after_seq=2",
            headers={"Origin": "http://localhost:5173"},
        ) as ws_resume:
            f_only = json.loads(ws_resume.receive_text())
            assert f_only["seq"] == 3

        # 4. Project channel receives lightweight events
        with client.websocket_connect(
            f"/api/ws/projects/{proj_id}",
            headers={"Origin": "http://localhost:5173"},
        ) as ws_proj:
            bus = application.state.event_bus
            bus.emit_project_event(proj_id, "files_changed", {"path": "main.py", "kind": "create"})
            msg = json.loads(ws_proj.receive_text())
            assert msg["v"] == 1
            assert msg["type"] == "files_changed"
            assert msg["payload"]["path"] == "main.py"
