"""Phase 5 REST endpoints for sources, research notes, search settings, and browser kill switch."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.authz.deps import authorize_task, require_permission
from app.authz.policy import Principal
from app.core.events import BrowserSessionClosedEvent, EventBus
from app.db.models import AppSetting, Citation, ResearchNote, Source, SourceChunk, utcnow
from app.deps import get_db_session, get_event_bus
from app.errors import NotFoundError
from app.research.search.providers import (
    BraveSearchProvider,
    DuckDuckGoLiteSearchProvider,
    GoogleSearchProvider,
    SearXNGSearchProvider,
    TavilySearchProvider,
)

router = APIRouter(tags=["research"])

_SEARCH_SETTINGS_KEY = "search_settings"


class SearchSettingsPayload(BaseModel):
    provider: str = "duckduckgo"
    searxng_url: str = "http://localhost:8080"
    brave_api_key: str | None = None
    tavily_api_key: str | None = None
    google_api_key: str | None = None
    google_cse_id: str | None = None
    domain_allowlist: list[str] = Field(default_factory=list)
    domain_denylist: list[str] = Field(default_factory=list)
    max_searches: int = 8
    max_pages: int = 15
    max_browser_actions: int = 30
    browser_enabled: bool = False
    respect_robots: bool = True
    user_agent: str = "MyEngineerBot/1.0"


@router.get("/api/tasks/{task_id}/sources")
async def list_task_sources(
    task_id: uuid.UUID,
    principal: Principal = Depends(require_permission("research.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List fetched web/PDF sources for a task."""
    await authorize_task(session, principal, task_id, "research.read")
    rows = list(
        (
            await session.execute(
                select(Source).where(Source.task_id == task_id).order_by(Source.fetched_at)  # type: ignore[arg-type]
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "task_id": str(r.task_id),
            "url": r.url,
            "canonical_url": r.canonical_url,
            "title": r.title,
            "domain": r.domain,
            "fetched_at": r.fetched_at.isoformat(),
            "status": r.status,
            "quality_score": r.quality_score,
            "flags": r.flags_json,
            "extraction_method": r.extraction_method,
            "chunk_count": r.chunk_count,
        }
        for r in rows
    ]


@router.get("/api/tasks/{task_id}/sources/{source_id}")
async def get_source_detail(
    task_id: uuid.UUID,
    source_id: uuid.UUID,
    principal: Principal = Depends(require_permission("research.read")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Return source metadata and paginated Markdown chunks (no raw HTML)."""
    await authorize_task(session, principal, task_id, "research.read")
    src = await session.get(Source, source_id)
    if src is None or src.task_id != task_id:
        raise NotFoundError(f"Source '{source_id}' not found")
    chunks = list(
        (
            await session.execute(
                select(SourceChunk)
                .where(SourceChunk.source_id == source_id)
                .order_by(SourceChunk.idx)  # type: ignore[arg-type]
            )
        )
        .scalars()
        .all()
    )
    return {
        "id": str(src.id),
        "url": src.url,
        "title": src.title,
        "domain": src.domain,
        "quality_score": src.quality_score,
        "flags": src.flags_json,
        "extraction_method": src.extraction_method,
        "chunks": [{"idx": c.idx, "text": c.text, "token_count": c.token_count} for c in chunks],
    }


@router.get("/api/tasks/{task_id}/research")
async def get_task_research(
    task_id: uuid.UUID,
    principal: Principal = Depends(require_permission("research.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """Return synthesized ResearchNotes with validated citations for a task."""
    await authorize_task(session, principal, task_id, "research.read")
    notes = list(
        (
            await session.execute(
                select(ResearchNote)
                .where(ResearchNote.task_id == task_id)
                .order_by(ResearchNote.created_at)  # type: ignore[arg-type]
            )
        )
        .scalars()
        .all()
    )
    out: list[dict[str, Any]] = []
    for n in notes:
        cits = list(
            (await session.execute(select(Citation).where(Citation.note_id == n.id)))
            .scalars()
            .all()
        )
        out.append(
            {
                "id": str(n.id),
                "question": n.question,
                "confidence": n.confidence,
                "notes": n.notes_json,
                "citations": [
                    {
                        "id": str(c.id),
                        "source_id": str(c.source_id),
                        "chunk_idx": c.chunk_idx,
                        "excerpt": c.excerpt,
                    }
                    for c in cits
                ],
                "created_at": n.created_at.isoformat(),
            }
        )
    return out


@router.get("/api/settings/search")
async def get_search_settings(
    _principal: Principal = Depends(require_permission("settings.read")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Return effective search/research configuration (masking API keys)."""
    row = (
        await session.execute(select(AppSetting).where(AppSetting.key == _SEARCH_SETTINGS_KEY))
    ).scalar_one_or_none()
    data = dict(row.value_json) if row else {}
    cfg = SearchSettingsPayload.model_validate(data)
    dumped = cfg.model_dump()
    dumped["brave_configured"] = bool(cfg.brave_api_key)
    dumped["tavily_configured"] = bool(cfg.tavily_api_key)
    dumped["google_configured"] = bool(cfg.google_api_key and cfg.google_cse_id)
    dumped["brave_api_key"] = None
    dumped["tavily_api_key"] = None
    dumped["google_api_key"] = None
    return dumped


@router.put("/api/settings/search")
async def update_search_settings(
    payload: SearchSettingsPayload,
    _principal: Principal = Depends(require_permission("settings.write")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Update search provider, domain lists, budgets, and browser settings."""
    row = (
        await session.execute(select(AppSetting).where(AppSetting.key == _SEARCH_SETTINGS_KEY))
    ).scalar_one_or_none()
    existing = dict(row.value_json) if row else {}
    new_data = payload.model_dump()
    if not payload.brave_api_key and existing.get("brave_api_key"):
        new_data["brave_api_key"] = existing["brave_api_key"]
    if not payload.tavily_api_key and existing.get("tavily_api_key"):
        new_data["tavily_api_key"] = existing["tavily_api_key"]
    if not payload.google_api_key and existing.get("google_api_key"):
        new_data["google_api_key"] = existing["google_api_key"]

    if row is None:
        row = AppSetting(key=_SEARCH_SETTINGS_KEY, value_json=new_data)
    else:
        row.value_json = new_data
        row.updated_at = utcnow()
    session.add(row)
    await session.commit()
    return await get_search_settings(_principal=_principal, session=session)


@router.post("/api/settings/search/test")
async def test_search_provider(
    _principal: Principal = Depends(require_permission("settings.write")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Run a health check against the configured search provider."""
    row = (
        await session.execute(select(AppSetting).where(AppSetting.key == _SEARCH_SETTINGS_KEY))
    ).scalar_one_or_none()
    cfg = SearchSettingsPayload.model_validate(dict(row.value_json) if row else {})
    try:
        if cfg.provider == "searxng":
            ok = await SearXNGSearchProvider(base_url=cfg.searxng_url).health_check()
        elif cfg.provider == "brave":
            ok = await BraveSearchProvider(api_key=cfg.brave_api_key or "").health_check()
        elif cfg.provider == "tavily":
            ok = await TavilySearchProvider(api_key=cfg.tavily_api_key or "").health_check()
        elif cfg.provider == "google":
            ok = await GoogleSearchProvider(
                api_key=cfg.google_api_key or "",
                cse_id=cfg.google_cse_id or "",
            ).health_check()
        else:
            ok = await DuckDuckGoLiteSearchProvider().health_check()
        return {"provider": cfg.provider, "ok": ok, "error": None if ok else "Health check failed"}
    except Exception as exc:
        return {"provider": cfg.provider, "ok": False, "error": str(exc)}


@router.post("/api/tasks/{task_id}/browser/close")
async def close_task_browser(
    task_id: uuid.UUID,
    principal: Principal = Depends(require_permission("research.write")),
    session: AsyncSession = Depends(get_db_session),
    event_bus: EventBus = Depends(get_event_bus),
) -> dict[str, str]:
    """User kill switch to close any active browser session for a task."""
    await authorize_task(session, principal, task_id, "research.write")
    await event_bus.emit(
        task_id,
        BrowserSessionClosedEvent(session_id="user_killed", reason="user_kill_switch"),
    )
    return {"status": "closed"}
