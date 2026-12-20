"""Integration tests for Phase 0 endpoints, migrations, and SQLite pragmas."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


async def test_health_and_version(client: AsyncClient) -> None:
    res = await client.get("/api/health", headers={"X-Request-ID": "req-123"})
    assert res.status_code == 200
    assert res.headers["X-Request-ID"] == "req-123"
    assert res.json() == {"status": "ok", "database": "ok"}

    ver = await client.get("/api/version")
    assert ver.status_code == 200
    assert ver.json()["environment"] == "test"


async def test_sqlite_wal_and_foreign_keys_enabled(app: object) -> None:
    engine: AsyncEngine = app.state.engine  # type: ignore[attr-defined]
    async with engine.connect() as conn:
        journal_mode = (await conn.execute(text("PRAGMA journal_mode;"))).scalar_one()
        fk_enabled = (await conn.execute(text("PRAGMA foreign_keys;"))).scalar_one()
    assert str(journal_mode).lower() == "wal"
    assert fk_enabled == 1


async def test_project_crud_and_workspace_lifecycle(client: AsyncClient) -> None:
    create_res = await client.post(
        "/api/projects",
        json={"name": "Alpha Project", "description": "First test project"},
    )
    assert create_res.status_code == 201
    proj = create_res.json()
    workspace_path = Path(proj["workspace_path"])
    assert workspace_path.exists() and workspace_path.is_dir()

    # Duplicate name -> 409 with standard error envelope
    dup_res = await client.post(
        "/api/projects",
        json={"name": "Alpha Project"},
    )
    assert dup_res.status_code == 409
    assert dup_res.json()["error"]["code"] == "conflict"
    assert "request_id" in dup_res.json()["error"]

    # Invalid name -> 422
    bad_res = await client.post("/api/projects", json={"name": "../escape"})
    assert bad_res.status_code == 422
    assert bad_res.json()["error"]["code"] == "validation_error"

    # List & Get
    list_res = await client.get("/api/projects")
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1

    get_res = await client.get(f"/api/projects/{proj['id']}")
    assert get_res.status_code == 200
    assert get_res.json()["name"] == "Alpha Project"

    # Patch
    patch_res = await client.patch(
        f"/api/projects/{proj['id']}",
        json={"description": "Updated description", "settings_json": {"theme": "dark"}},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["description"] == "Updated description"
    assert patch_res.json()["settings_json"] == {"theme": "dark"}

    # Delete removes workspace
    del_res = await client.delete(f"/api/projects/{proj['id']}")
    assert del_res.status_code == 204
    assert not workspace_path.exists()

    missing_res = await client.get(f"/api/projects/{proj['id']}")
    assert missing_res.status_code == 404


async def test_messages_create_and_cursor_pagination(client: AsyncClient) -> None:
    proj = (await client.post("/api/projects", json={"name": "ChatProj"})).json()
    pid = proj["id"]

    for idx in range(5):
        res = await client.post(
            f"/api/projects/{pid}/messages",
            json={"role": "user" if idx % 2 == 0 else "assistant", "content": f"msg-{idx}"},
        )
        assert res.status_code == 201

    page1 = (await client.get(f"/api/projects/{pid}/messages?limit=3")).json()
    assert len(page1["items"]) == 3
    assert page1["has_more"] is True
    assert page1["next_cursor"] is not None
    assert [m["content"] for m in page1["items"]] == ["msg-0", "msg-1", "msg-2"]

    page2 = (
        await client.get(f"/api/projects/{pid}/messages?limit=3&cursor={page1['next_cursor']}")
    ).json()
    assert len(page2["items"]) == 2
    assert page2["has_more"] is False
    assert page2["next_cursor"] is None
    assert [m["content"] for m in page2["items"]] == ["msg-3", "msg-4"]

    bad_cursor = await client.get(f"/api/projects/{pid}/messages?cursor=not-base64")
    assert bad_cursor.status_code == 400
    assert bad_cursor.json()["error"]["code"] == "invalid_cursor"


def test_alembic_migration_on_fresh_db(tmp_path: Path) -> None:
    db_file = tmp_path / "alembic_fresh.db"
    env = {"DATABASE_URL": f"sqlite+aiosqlite:///{db_file.as_posix()}"}
    backend_dir = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend_dir,
        env={**dict(**__import__("os").environ), **env},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert db_file.exists()
