"""Unit tests for configuration, logging redaction, and project path safety."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.errors import PathTraversalError
from app.logging import redact_secrets_processor
from app.services.project_service import ProjectService


def test_settings_invalid_database_url() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="not-a-url")


def test_settings_cors_origins_parsing() -> None:
    s1 = Settings(cors_origins="http://a.com, http://b.com")
    assert s1.cors_origins == ["http://a.com", "http://b.com"]

    s2 = Settings(cors_origins='["http://c.com"]')
    assert s2.cors_origins == ["http://c.com"]


def test_secret_redaction_processor() -> None:
    event = {
        "event": "test_call",
        "api_key": "super-secret",
        "nested": {"token": "abc", "note": "key=sk-1234567890abcdef"},
    }
    cleaned = redact_secrets_processor(None, "info", event)
    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["nested"]["token"] == "[REDACTED]"
    assert "sk-1234567890abcdef" not in cleaned["nested"]["note"]


def test_project_service_path_traversal_guard(tmp_path: Path) -> None:
    settings = Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 't.db').as_posix()}",
        data_dir=tmp_path / "data",
    )
    service = ProjectService(session=None, settings=settings)  # type: ignore[arg-type]

    with pytest.raises(PathTraversalError):
        service._safe_workspace_path(tmp_path / "outside")

    with pytest.raises(PathTraversalError):
        service._safe_workspace_path(settings.workspaces_dir)

    valid = service._safe_workspace_path(settings.workspaces_dir / "proj-1")
    assert valid == (settings.workspaces_dir / "proj-1").resolve()
