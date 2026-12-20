"""FastAPI application factory, lifespan, middleware, and router wiring."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.llm import router as llm_router
from app.api.messages import router as messages_router
from app.api.projects import router as projects_router
from app.api.settings import router as settings_router
from app.config import Settings
from app.db.session import create_engine_from_settings, create_session_factory
from app.errors import register_exception_handlers
from app.llm.registry import ModelRegistry
from app.logging import RequestIDMiddleware, configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or Settings()
    configure_logging(resolved_settings.log_level)

    engine = create_engine_from_settings(resolved_settings)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger = structlog.get_logger("app.lifecycle")
        resolved_settings.data_dir.mkdir(parents=True, exist_ok=True)
        resolved_settings.workspaces_dir.mkdir(parents=True, exist_ok=True)
        logger.info("application_startup", env=resolved_settings.app_env)
        try:
            yield
        finally:
            await engine.dispose()
            logger.info("application_shutdown")

    app = FastAPI(
        title="MyEngineer API",
        version=resolved_settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.model_registry = ModelRegistry()
    app.state.provider_overrides = {}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestIDMiddleware)

    register_exception_handlers(app)

    app.include_router(health_router)
    app.include_router(projects_router)
    app.include_router(messages_router)
    app.include_router(settings_router)
    app.include_router(llm_router)

    return app
