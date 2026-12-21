"""FastAPI application factory, lifespan, middleware, and router wiring."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.context import router as context_router
from app.api.evals import router as evals_router
from app.api.files import router as files_router
from app.api.health import router as health_router
from app.api.integrations import router as integrations_router
from app.api.llm import router as llm_router
from app.api.messages import router as messages_router
from app.api.plans import router as plans_router
from app.api.projects import router as projects_router
from app.api.research import router as research_router
from app.api.settings import router as settings_router
from app.api.tasks import router as tasks_router
from app.api.verify import router as verify_router
from app.api.ws import router as ws_router
from app.auth.rate_limit import RateLimiter
from app.config import Settings, validate_runtime_config
from app.core.events import EventBus
from app.core.task_manager import TaskManager
from app.db.session import create_engine_from_settings, create_session_factory
from app.errors import register_exception_handlers
from app.llm.registry import ModelRegistry
from app.logging import RequestIDMiddleware, configure_logging
from app.middleware.security import SecurityHeadersMiddleware
from app.observability.telemetry import configure_observability
from app.sandbox.manager import SandboxManager
from app.sandbox.policies import CommandPolicy
from app.tools.registry import create_default_registry


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or Settings()
    configure_logging(resolved_settings.log_level)
    validate_runtime_config(resolved_settings)

    redis_client = None
    if resolved_settings.redis_url:
        import redis.asyncio as aioredis

        redis_client = aioredis.from_url(resolved_settings.redis_url)

    engine = create_engine_from_settings(resolved_settings)
    session_factory = create_session_factory(engine)
    model_registry = ModelRegistry()
    event_bus = EventBus(
        session_factory,
        coalesce_ms=resolved_settings.event_coalesce_ms,
        redis_client=redis_client,
    )
    sandbox_manager = SandboxManager(resolved_settings)
    tool_registry = create_default_registry()
    command_policy = CommandPolicy()

    app = FastAPI(
        title="MyEngineer API",
        version=resolved_settings.app_version,
    )
    app.state.settings = resolved_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.model_registry = model_registry
    app.state.provider_overrides = {}
    app.state.event_bus = event_bus
    app.state.redis_client = redis_client
    app.state.rate_limiter = RateLimiter(redis_client)
    app.state.sandbox_manager = sandbox_manager
    app.state.tool_registry = tool_registry
    app.state.task_manager = TaskManager(
        settings=resolved_settings,
        session_factory=session_factory,
        model_registry=model_registry,
        event_bus=event_bus,
        sandbox_manager=sandbox_manager,
        tool_registry=tool_registry,
        command_policy=command_policy,
        provider_overrides_fn=lambda: app.state.provider_overrides,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        logger = structlog.get_logger("app.lifecycle")
        resolved_settings.data_dir.mkdir(parents=True, exist_ok=True)
        resolved_settings.workspaces_dir.mkdir(parents=True, exist_ok=True)
        if resolved_settings.app_env != "test":
            sandbox_manager.start_reaper()
        await event_bus.start_redis_listener()
        try:
            await application.state.task_manager.recover_interrupted_tasks()
        except Exception:
            logger.exception("crash_recovery_failed")
        logger.info(
            "application_startup", env=resolved_settings.app_env, mode=resolved_settings.app_mode
        )
        try:
            yield
        finally:
            await application.state.task_manager.shutdown()
            await event_bus.stop_redis_listener()
            if redis_client is not None:
                await redis_client.aclose()
            await sandbox_manager.shutdown()
            await engine.dispose()
            logger.info("application_shutdown")

    app.router.lifespan_context = lifespan

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(
        SecurityHeadersMiddleware,
        enable_hsts=(resolved_settings.app_mode == "server"),
    )
    app.add_middleware(RequestIDMiddleware)
    configure_observability(app, resolved_settings)

    register_exception_handlers(app)

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(integrations_router)
    app.include_router(evals_router)
    app.include_router(projects_router)
    app.include_router(messages_router)
    app.include_router(settings_router)
    app.include_router(llm_router)
    app.include_router(tasks_router)
    app.include_router(plans_router)
    app.include_router(research_router)
    app.include_router(verify_router)
    app.include_router(context_router)
    app.include_router(files_router)
    app.include_router(ws_router)

    return app
