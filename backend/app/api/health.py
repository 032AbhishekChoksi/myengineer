"""Health and version endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.session import check_db_connectivity
from app.deps import get_db_session, get_settings
from app.observability.telemetry import metrics_response
from app.schemas.common import HealthResponse, VersionResponse

router = APIRouter(tags=["system"])


@router.get("/healthz")
async def liveness() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}


@router.get("/readyz")
async def readiness(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    """Readiness probe reporting DB, sandbox runtime isolation level, and key provider."""
    db_ok = False
    try:
        db_ok = await check_db_connectivity(session)
    except Exception:
        db_ok = False
    payload = {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "unreachable",
        "app_mode": settings.app_mode,
        "sandbox_runtime": settings.sandbox_runtime,
        "key_provider": settings.key_provider,
        "egress_proxy_configured": bool(settings.sandbox_egress_proxy_url),
    }
    return JSONResponse(
        status_code=status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload,
    )


@router.get("/metrics")
async def prometheus_metrics() -> Response:
    """Prometheus metrics endpoint."""
    return metrics_response()


@router.get("/api/health", response_model=HealthResponse)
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


@router.get("/api/version", response_model=VersionResponse)
async def get_version(settings: Settings = Depends(get_settings)) -> VersionResponse:
    """Return application version and active environment."""
    return VersionResponse(version=settings.app_version, environment=settings.app_env)
