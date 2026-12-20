"""Common system response schemas."""

from __future__ import annotations

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    database: str


class VersionResponse(BaseModel):
    """Application version response."""

    version: str
    environment: str
