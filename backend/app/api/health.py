"""Health and version endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.session import check_db_connectivity
from app.deps import get_db_session, get_settings
from app.schemas.common import HealthResponse, VersionResponse

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    session: AsyncSession = Depends(get_db_session),
) -> HealthResponse | JSONResponse:
    """Check service and database connectivity."""
    try:
        ok = await check_db_connectivity(session)
    except Exception:
        ok = False

    if not ok:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "degraded", "database": "unreachable"},
        )
    return HealthResponse(status="ok", database="ok")


@router.get("/version", response_model=VersionResponse)
async def get_version(settings: Settings = Depends(get_settings)) -> VersionResponse:
    """Return application version and active environment."""
    return VersionResponse(version=settings.app_version, environment=settings.app_env)
