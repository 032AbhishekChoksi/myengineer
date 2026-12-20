"""FastAPI dependency injection providers."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.events import EventBus
from app.core.task_manager import TaskManager
from app.llm.base import LLMProvider
from app.llm.gateway import LLMGateway
from app.llm.registry import ModelRegistry
from app.llm.usage import UsageService
from app.sandbox.manager import SandboxManager
from app.services.credential_service import CredentialService
from app.services.message_service import MessageService
from app.services.project_service import ProjectService
from app.tools.registry import ToolRegistry


def get_settings(request: Request) -> Settings:
    """Return the application Settings instance stored on app state."""
    return request.app.state.settings  # type: ignore[no-any-return]


def get_model_registry(request: Request) -> ModelRegistry:
    """Return the ModelRegistry stored on app state."""
    return request.app.state.model_registry  # type: ignore[no-any-return]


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


def get_credential_service(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    registry: ModelRegistry = Depends(get_model_registry),
) -> CredentialService:
    """Provide a request-scoped CredentialService."""
    return CredentialService(session=session, settings=settings, registry=registry)


def get_usage_service(
    session: AsyncSession = Depends(get_db_session),
) -> UsageService:
    """Provide a request-scoped UsageService."""
    return UsageService(session=session)


def get_llm_gateway(
    request: Request,
    settings: Settings = Depends(get_settings),
    registry: ModelRegistry = Depends(get_model_registry),
    credentials: CredentialService = Depends(get_credential_service),
    usage_service: UsageService = Depends(get_usage_service),
) -> LLMGateway:
    """Provide a request-scoped LLMGateway."""
    overrides: dict[str, LLMProvider] = getattr(request.app.state, "provider_overrides", {})
    return LLMGateway(
        settings=settings,
        registry=registry,
        credentials=credentials,
        usage_service=usage_service,
        provider_overrides=overrides,
    )


def get_event_bus(request: Request) -> EventBus:
    """Return the EventBus stored on app state."""
    return request.app.state.event_bus  # type: ignore[no-any-return]


def get_sandbox_manager(request: Request) -> SandboxManager:
    """Return the SandboxManager stored on app state."""
    return request.app.state.sandbox_manager  # type: ignore[no-any-return]


def get_tool_registry(request: Request) -> ToolRegistry:
    """Return the ToolRegistry stored on app state."""
    return request.app.state.tool_registry  # type: ignore[no-any-return]


def get_task_manager(request: Request) -> TaskManager:
    """Return the TaskManager stored on app state."""
    return request.app.state.task_manager  # type: ignore[no-any-return]
