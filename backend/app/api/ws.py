"""WebSocket streaming endpoints for task events and project-level updates."""

from __future__ import annotations

import asyncio
import contextlib
import uuid

import structlog
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status

from app.authz.deps import UnauthorizedError, get_ws_principal, local_principal
from app.authz.policy import Principal
from app.config import Settings
from app.core.events import EventBus, EventEnvelope, ProjectChannelEvent
from app.db.models import Project, Task

logger = structlog.get_logger("app.api.ws")

router = APIRouter(tags=["ws"])

_HEARTBEAT_INTERVAL_S = 20.0
_MAX_QUEUE_SIZE = 1000


def _validate_ws_origin(websocket: WebSocket, settings: Settings) -> bool:
    origin = websocket.headers.get("origin")
    if not origin:
        return settings.app_mode == "local"
    if "*" in settings.cors_origins and settings.app_mode == "local":
        return True
    return origin in settings.cors_origins


@router.websocket("/api/ws/tasks/{task_id}")
async def ws_task_events(
    websocket: WebSocket,
    task_id: uuid.UUID,
    after_seq: int = Query(default=0, ge=0),
    ticket: str | None = Query(default=None),
) -> None:
    """Stream task events: replay persisted events (seq > after_seq), then live fan-out."""
    settings: Settings = websocket.app.state.settings
    if not _validate_ws_origin(websocket, settings):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed")
        return

    try:
        principal: Principal = (
            local_principal()
            if (settings.app_mode == "local" and not ticket)
            else await get_ws_principal(websocket, ticket=ticket)
        )
    except UnauthorizedError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    session_factory = websocket.app.state.session_factory
    async with session_factory() as session:
        task = await session.get(Task, task_id)
        if task is None:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Task not found")
            return
        if (
            principal.auth_method != "local"
            and not principal.is_superadmin
            and task.org_id is not None
            and principal.org_id != task.org_id
        ):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Forbidden")
            return

    event_bus: EventBus = websocket.app.state.event_bus
    # Subscribe BEFORE querying DB so live events arriving during replay are buffered
    queue: asyncio.Queue[EventEnvelope] = event_bus.subscribe(task_id, maxsize=_MAX_QUEUE_SIZE)
    await websocket.accept()

    last_sent_seq = after_seq

    async def _send_envelope(env: EventEnvelope) -> None:
        nonlocal last_sent_seq
        if env.seq > 0 and env.seq <= last_sent_seq:
            return
        await websocket.send_text(env.model_dump_json())
        if env.seq > 0:
            last_sent_seq = env.seq

    async def _heartbeat_loop() -> None:
        while True:
            await asyncio.sleep(_HEARTBEAT_INTERVAL_S)
            await websocket.send_json({"v": 1, "type": "ping"})

    async def _recv_loop() -> None:
        while True:
            await websocket.receive_text()

    hb_task = asyncio.create_task(_heartbeat_loop())
    recv_task = asyncio.create_task(_recv_loop())

    try:
        # Phase 1: Replay persisted events in batches
        while True:
            batch = await event_bus.get_events(task_id, after_seq=last_sent_seq, limit=500)
            if not batch:
                break
            for env in batch:
                await _send_envelope(env)
            if len(batch) < 500:
                break

        # Phase 2: Drain buffered & live events, deduplicating by seq
        while True:
            get_task = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait(
                {get_task, recv_task, hb_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if recv_task in done or hb_task in done:
                get_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await get_task
                # Propagate disconnect/error
                for t in (recv_task, hb_task):
                    if t in done:
                        t.result()
                break

            env = get_task.result()
            if queue.qsize() >= _MAX_QUEUE_SIZE - 1:
                # Slow-consumer policy: close so client can reconnect and resume from last_sent_seq
                logger.warning("ws_slow_consumer_dropped", task_id=str(task_id))
                await websocket.close(code=1008, reason="Slow consumer")
                break
            await _send_envelope(env)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("ws_task_closed", task_id=str(task_id))
    finally:
        hb_task.cancel()
        recv_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.gather(hb_task, recv_task, return_exceptions=True)
        event_bus.unsubscribe(task_id, queue)


@router.websocket("/api/ws/projects/{project_id}")
async def ws_project_events(
    websocket: WebSocket,
    project_id: uuid.UUID,
    ticket: str | None = Query(default=None),
) -> None:
    """Stream lightweight project-level updates (task_status_changed, files_changed)."""
    settings: Settings = websocket.app.state.settings
    if not _validate_ws_origin(websocket, settings):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed")
        return

    try:
        principal: Principal = (
            local_principal()
            if (settings.app_mode == "local" and not ticket)
            else await get_ws_principal(websocket, ticket=ticket)
        )
    except UnauthorizedError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    session_factory = websocket.app.state.session_factory
    async with session_factory() as session:
        project = await session.get(Project, project_id)
        if project is None:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Project not found")
            return
        if (
            principal.auth_method != "local"
            and not principal.is_superadmin
            and project.org_id is not None
            and principal.org_id != project.org_id
        ):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Forbidden")
            return

    event_bus: EventBus = websocket.app.state.event_bus
    queue: asyncio.Queue[ProjectChannelEvent] = event_bus.subscribe_project(project_id)
    await websocket.accept()

    async def _heartbeat_loop() -> None:
        while True:
            await asyncio.sleep(_HEARTBEAT_INTERVAL_S)
            await websocket.send_json({"v": 1, "type": "ping"})

    async def _recv_loop() -> None:
        while True:
            await websocket.receive_text()

    hb_task = asyncio.create_task(_heartbeat_loop())
    recv_task = asyncio.create_task(_recv_loop())

    try:
        while True:
            get_task = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait(
                {get_task, recv_task, hb_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if recv_task in done or hb_task in done:
                get_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await get_task
                break
            ev = get_task.result()
            await websocket.send_text(ev.model_dump_json())
    except WebSocketDisconnect:
        pass
    finally:
        hb_task.cancel()
        recv_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.gather(hb_task, recv_task, return_exceptions=True)
        event_bus.unsubscribe_project(project_id, queue)
