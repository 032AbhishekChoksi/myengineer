"""Retention job purging expired SearchCache, PageCache, and old SourceChunk rows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import PageCache, SearchCache, SourceChunk


async def purge_expired_research_data(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    chunk_ttl_days: int = 7,
) -> dict[str, int]:
    """Delete expired cache entries and SourceChunk text older than chunk_ttl_days."""
    now = datetime.now(UTC)
    chunk_cutoff = now - timedelta(days=chunk_ttl_days)

    async with session_factory() as session:
        r1 = await session.execute(delete(SearchCache).where(SearchCache.expires_at < now))  # type: ignore[arg-type]
        r2 = await session.execute(delete(PageCache).where(PageCache.expires_at < now))  # type: ignore[arg-type]
        r3 = await session.execute(delete(SourceChunk).where(SourceChunk.created_at < chunk_cutoff))  # type: ignore[arg-type]
        await session.commit()

    return {
        "search_cache_deleted": int(r1.rowcount or 0),  # type: ignore[attr-defined]
        "page_cache_deleted": int(r2.rowcount or 0),  # type: ignore[attr-defined]
        "source_chunks_deleted": int(r3.rowcount or 0),  # type: ignore[attr-defined]
    }
