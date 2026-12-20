"""Pydantic schemas for project endpoints."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,119}$")


class ProjectCreate(BaseModel):
    """Payload to create a new project."""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    settings_json: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Sanitize and validate project name against unsafe characters."""
        cleaned = value.strip()
        if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned:
            raise ValueError("Project name contains invalid path characters")
        if not _SAFE_NAME_RE.match(cleaned):
            raise ValueError(
                "Project name must start with an alphanumeric character and contain only "
                "letters, numbers, spaces, '.', '_', or '-'"
            )
        return cleaned


class ProjectUpdate(BaseModel):
    """Payload to update an existing project."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    settings_json: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Sanitize and validate updated project name if provided."""
        if value is None:
            return None
        return ProjectCreate.validate_name(value)


class ProjectResponse(BaseModel):
    """Serialized project representation."""

    id: uuid.UUID
    name: str
    description: str
    workspace_path: str
    settings_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
