"""Phase 8 integration tests: IDOR, canary secrets, leases/fencing, EventBus, quotas, audit."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select

from app.audit.service import AuditService
from app.auth.service import AuthService
from app.config import Settings
from app.core.events import EventBus, EventEnvelope, TaskStartedEvent
from app.core.leases import FencingError, LeaseManager
from app.db.models import Event, Project, Quota, Task, TaskStatus, WorkerLease, utcnow
from app.main import create_app
from app.queue.base import QueuedTask
from app.queue.in_process import InProcessTaskQueue
from app.quota.service import QuotaExceededError, QuotaService, estimate_task_cost
from app.security.redactor import Redactor


async def test_idor_cross_tenant_isolation_suite(tmp_path: Path) -> None:
    """Tenant B cannot access or mutate Tenant A's projects, tasks, files, or secrets."""
    db_path = tmp_path / "idor.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = create_app(
        Settings(
            app_env="test",
            app_mode="local",
            data_dir=tmp_path,
            database_url=f"sqlite+aiosqlite:///{db_path}",
        )
    )
    app.state.settings.app_mode = "server"
    app.state.settings.cors_origins = ["http://testserver"]

    async with sf() as session:
        auth = AuthService(session=session, settings=app.state.settings)
        app.state.settings.registration_mode = "open"
        u_a = await auth.register_user(email="alice@a.com", password="very-strong-password-a")
        u_b = await auth.register_user(email="bob@b.com", password="very-strong-password-b")
        assert u_a.id != u_b.id

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client_a:
        r_la = await client_a.post(
            "/api/auth/login",
            json={"email": "alice@a.com", "password": "very-strong-password-a"},
        )
        csrf_a = r_la.json()["csrf_token"]
        r_pa = await client_a.post(
            "/api/projects",
            json={"name": "tenant-a-proj"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_pa.status_code == 201
        proj_a_id = r_pa.json()["id"]

        r_ta = await client_a.post(
            f"/api/projects/{proj_a_id}/tasks",
            json={"goal": "hello"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_ta.status_code == 202
        task_a_id = r_ta.json()["id"]

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client_b:
        r_lb = await client_b.post(
            "/api/auth/login",
            json={"email": "bob@b.com", "password": "very-strong-password-b"},
        )
        csrf_b = r_lb.json()["csrf_token"]

        # Tenant B lists projects -> must not see Tenant A's project
        r_list = await client_b.get("/api/projects")
        assert r_list.status_code == 200
        assert all(p["id"] != proj_a_id for p in r_list.json())

        # Cross-tenant endpoints must return 403/404 without leaking existence
        for method, url in (
            ("GET", f"/api/projects/{proj_a_id}"),
            ("PATCH", f"/api/projects/{proj_a_id}"),
            ("DELETE", f"/api/projects/{proj_a_id}"),
            ("GET", f"/api/projects/{proj_a_id}/files"),
            ("GET", f"/api/projects/{proj_a_id}/tasks"),
            ("GET", f"/api/projects/{proj_a_id}/secrets"),
            ("GET", f"/api/tasks/{task_a_id}"),
            ("GET", f"/api/tasks/{task_a_id}/events"),
            ("GET", f"/api/tasks/{task_a_id}/changes"),
            ("GET", f"/api/tasks/{task_a_id}/sources"),
            ("GET", f"/api/tasks/{task_a_id}/plan"),
        ):
            res = await client_b.request(
                method,
                url,
                headers={"X-CSRF-Token": csrf_b} if method != "GET" else {},
                json={"name": "hijack"} if method == "PATCH" else None,
            )
            assert res.status_code in (403, 404), f"{method} {url} returned {res.status_code}"

    await app.state.engine.dispose()
    await engine.dispose()


async def test_canary_secrets_never_leak_through_events_or_exports(tmp_path: Path) -> None:
    db_path = tmp_path / "canary.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    canary = "CANARY_TOKEN_XYZ_987654321"
    redactor = Redactor([canary])
    bus = EventBus(sf, coalesce_ms=0, redactor=redactor)

    async with sf() as session:
        proj = Project(
            name="canary-proj",
            workspace_path=str(tmp_path / "ws"),
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(proj)
        await session.flush()
        task = Task(
            project_id=proj.id,
            goal=f"use {canary}",
            model="fake/model",
            created_at=utcnow(),
        )
        session.add(task)
        await session.commit()
        task_id = task.id
        proj_id = proj.id

    await bus.emit(
        task_id,
        TaskStartedEvent(project_id=str(proj_id), goal=f"leaked {canary}", model="fake"),
    )

    async with sf() as session:
        ev = (await session.execute(select(Event).where(Event.task_id == task_id))).scalar_one()
        assert canary not in str(ev.payload_json)
        audit = AuditService(session, redactor=redactor)
        zip_bytes = await audit.export_project_zip(proj_id)
        assert canary.encode("utf-8") not in zip_bytes

    # InProcessTaskQueue lock & dispatch
    q_proc = InProcessTaskQueue()
    item = QueuedTask(task_id=uuid.uuid4(), project_id=uuid.uuid4(), goal="g", model="m")
    assert await q_proc.acquire_project_lock(item.project_id, "w1")
    assert not await q_proc.acquire_project_lock(item.project_id, "w2")
    await q_proc.release_project_lock(item.project_id, "w1")
    await q_proc.enqueue(item)
    assert await q_proc.depth() == 1
    got_item = await q_proc.dequeue(timeout_s=0.1)
    assert got_item is not None and got_item.task_id == item.task_id

    await engine.dispose()


async def test_leases_fencing_and_cross_replica_eventbus(tmp_path: Path) -> None:
    db_path = tmp_path / "lease.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with sf() as session:
        proj = Project(
            name="p", workspace_path=str(tmp_path / "ws"), created_at=utcnow(), updated_at=utcnow()
        )
        session.add(proj)
        await session.flush()
        task = Task(
            project_id=proj.id,
            goal="g",
            model="m",
            status=TaskStatus.RUNNING.value,
            created_at=utcnow(),
        )
        session.add(task)
        await session.commit()
        tid = task.id

    lm = LeaseManager(sf, lease_ttl_s=60)
    tok1 = await lm.acquire_lease(tid, "worker-1")
    assert tok1 == 1
    assert await lm.renew_lease(tid, "worker-1", tok1)

    # Simulate lease expiry & takeover
    async with sf() as session:
        lease_row = await session.get(WorkerLease, tid)
        assert lease_row is not None
        lease_row.expires_at = utcnow() - timedelta(seconds=10)
        session.add(lease_row)
        await session.commit()

    recovered = await lm.reap_expired_leases(recovery_policy="interrupt")
    assert tid in recovered

    # Zombie worker-1's late write with stale tok1 is rejected by fencing
    with pytest.raises(FencingError, match="Stale fencing token"):
        await lm.fenced_task_update(tid, tok1, status="completed")

    # Cross-replica EventBus fanout
    bus_replica_2 = EventBus(sf, coalesce_ms=0)
    q = bus_replica_2.subscribe(tid)
    env = EventEnvelope(
        v=1, seq=42, type="assistant_message", ts=utcnow(), payload={"step": 1, "content": "hi"}
    )
    bus_replica_2.fanout_remote_envelope(tid, env)
    got = q.get_nowait()
    assert got.seq == 42

    # InProcessTaskQueue lock & dispatch
    q_proc = InProcessTaskQueue()
    item = QueuedTask(task_id=uuid.uuid4(), project_id=uuid.uuid4(), goal="g", model="m")
    assert await q_proc.acquire_project_lock(item.project_id, "w1")
    assert not await q_proc.acquire_project_lock(item.project_id, "w2")
    await q_proc.release_project_lock(item.project_id, "w1")
    await q_proc.enqueue(item)
    assert await q_proc.depth() == 1
    got_item = await q_proc.dequeue(timeout_s=0.1)
    assert got_item is not None and got_item.task_id == item.task_id

    await engine.dispose()


async def test_quotas_audit_chain_and_verified_purge(tmp_path: Path) -> None:
    db_path = tmp_path / "qa.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    est = estimate_task_cost(intent="build")
    assert est.estimated_tokens > 0 and est.estimated_cost_usd > 0

    ws_dir = tmp_path / "ws_purge"
    ws_dir.mkdir()
    (ws_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")

    async with sf() as session:
        org_id = uuid.uuid4()
        proj = Project(
            name="purge-me",
            workspace_path=str(ws_dir),
            org_id=org_id,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(proj)
        await session.flush()

        session.add(
            Quota(scope_type="org", scope_id=org_id, monthly_cost_usd=1.0, updated_at=utcnow())
        )
        await session.commit()

        qs = QuotaService(session)
        await qs.check_preflight(org_id=org_id, user_id=None, project_id=proj.id)
        await qs.record_usage(
            org_id=org_id, user_id=None, project_id=proj.id, cost_usd=1.5, tokens=5000
        )
        with pytest.raises(QuotaExceededError):
            await qs.check_preflight(org_id=org_id, user_id=None, project_id=proj.id)

        audit = AuditService(session)
        await audit.log(
            action="project.create",
            resource_type="project",
            resource_id=str(proj.id),
            org_id=org_id,
        )
        await audit.log(action="task.start", resource_type="task", resource_id="t1", org_id=org_id)
        ok, count, err = await audit.verify_chain()
        assert ok and count == 2 and err is None

        purge_res = await audit.purge_project_data(proj.id)
        assert purge_res["deleted_projects"] == 1
        assert purge_res["remaining_projects"] == 0
        assert not ws_dir.exists()

    # InProcessTaskQueue lock & dispatch
    q_proc = InProcessTaskQueue()
    item = QueuedTask(task_id=uuid.uuid4(), project_id=uuid.uuid4(), goal="g", model="m")
    assert await q_proc.acquire_project_lock(item.project_id, "w1")
    assert not await q_proc.acquire_project_lock(item.project_id, "w2")
    await q_proc.release_project_lock(item.project_id, "w1")
    await q_proc.enqueue(item)
    assert await q_proc.depth() == 1
    got_item = await q_proc.dequeue(timeout_s=0.1)
    assert got_item is not None and got_item.task_id == item.task_id

    await engine.dispose()
