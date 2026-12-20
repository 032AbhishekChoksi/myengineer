"""FastAPI dependency injection providers."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.services.message_service import MessageService
from app.services.project_service import ProjectService


def get_settings(request: Request) -> Settings:
    """Return the application Settings instance stored on app state."""
    return request.app.state.settings  # type: ignore[no-any-return]


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an async SQLAlchemy session per request."""
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def get_project_service(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> ProjectService:
    """Provide a request-scoped ProjectService."""
    return ProjectService(session=session, settings=settings)


def get_message_service(
    session: AsyncSession = Depends(get_db_session),
) -> MessageService:
    """Provide a request-scoped MessageService."""
    return MessageService(session=session)
