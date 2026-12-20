"""Shared pytest fixtures for backend unit and integration tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel import SQLModel

from app.config import Settings
from app.main import create_app


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    """Create isolated per-test application settings."""
    data_dir = tmp_path / "data"
    db_path = data_dir / "test.db"
    return Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
        data_dir=data_dir,
        secret_key_file=data_dir / "secret.key",
        cors_origins=["http://localhost:5173"],
        log_level="WARNING",
        sandbox_backend="fake",
        event_coalesce_ms=0,
    )


@pytest.fixture
async def app(test_settings: Settings) -> AsyncIterator[object]:
    """Create a FastAPI app with an initialized schema for testing."""
    application = create_app(test_settings)
    engine: AsyncEngine = application.state.engine
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)

    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: object) -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to the FastAPI ASGI app."""
    transport = ASGITransport(app=app)  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
