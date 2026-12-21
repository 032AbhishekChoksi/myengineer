"""LLM catalog, SSE chat streaming, and usage reporting endpoints."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Literal, cast

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.deps import authorize_project, require_permission
from app.authz.policy import Principal
from app.db.models import MessageRole
from app.deps import (
    get_credential_service,
    get_db_session,
    get_llm_gateway,
    get_message_service,
    get_model_registry,
    get_project_service,
    get_usage_service,
)
from app.llm.gateway import LLMGateway
from app.llm.registry import ModelRegistry
from app.llm.types import (
    ChatMessage,
    LLMError,
    LLMRequest,
    LLMRequestMetadata,
    ModelInfo,
    TokenUsage,
)
from app.llm.usage import UsageService
from app.schemas.llm import (
    ChatStreamRequest,
    UsageSummaryResponse,
    format_sse_event,
)
from app.schemas.message import MessageCreate
from app.services.credential_service import CredentialService
from app.services.message_service import MessageService
from app.services.project_service import ProjectService

router = APIRouter(tags=["llm"])


@router.get("/api/llm/models", response_model=list[ModelInfo])
async def list_llm_models(
    _principal: Principal = Depends(require_permission("settings.read")),
    registry: ModelRegistry = Depends(get_model_registry),
    credentials: CredentialService = Depends(get_credential_service),
) -> list[ModelInfo]:
    """Return the model catalog annotated with provider availability."""
    statuses = {
        s["provider"]: bool(s["configured"]) for s in await credentials.list_provider_statuses()
    }
    models = registry.list_models()
    for model in models:
        model.available = statuses.get(model.provider, False)
    return models


@router.get("/api/llm/usage", response_model=UsageSummaryResponse)
async def get_llm_usage(
    project_id: uuid.UUID | None = Query(default=None),
    from_dt: datetime | None = Query(default=None, alias="from"),
    to_dt: datetime | None = Query(default=None, alias="to"),
    principal: Principal = Depends(require_permission("usage.read")),
    session: AsyncSession = Depends(get_db_session),
    usage_service: UsageService = Depends(get_usage_service),
) -> UsageSummaryResponse:
    """Return aggregated token counts and costs filtered by project and date range."""
    if project_id is not None:
        await authorize_project(session, principal, project_id, "usage.read")
    summary = await usage_service.summarize(
        project_id=project_id,
        from_dt=from_dt,
        to_dt=to_dt,
    )
    return UsageSummaryResponse.model_validate(summary)


@router.post("/api/projects/{project_id}/chat")
async def stream_project_chat(
    project_id: uuid.UUID,
    payload: ChatStreamRequest,
    request: Request,
    principal: Principal = Depends(require_permission("messages.create")),
    session: AsyncSession = Depends(get_db_session),
    project_service: ProjectService = Depends(get_project_service),
    message_service: MessageService = Depends(get_message_service),
    gateway: LLMGateway = Depends(get_llm_gateway),
) -> StreamingResponse:
    """Stream an assistant reply via SSE, persisting user and assistant messages."""
    await authorize_project(session, principal, project_id, "messages.create")
    await project_service.get_project(project_id)

    # Persist the user message before starting the LLM stream
    await message_service.create_message(
        project_id,
        MessageCreate(role=MessageRole.USER, content=payload.content),
    )

    history_page = await message_service.list_messages(project_id, limit=50)
    chat_messages = [
        ChatMessage(
            role=cast(
                Literal["system", "user", "assistant"],
                m.role if m.role in ("system", "user", "assistant") else "user",
            ),
            content=m.content,
        )
        for m in history_page.items
    ]

    llm_req = LLMRequest(
        model=payload.model or "",
        messages=chat_messages,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        metadata=LLMRequestMetadata(project_id=project_id, purpose="chat"),
    )
    role = None if payload.model else (payload.role or "coding")

    async def event_generator() -> AsyncIterator[str]:
        collected: list[str] = []
        final_usage: TokenUsage | None = None
        interrupted = False
        resolved_model = payload.model or f"role:{role}"

        try:
            async for chunk in gateway.stream(llm_req, role=role):
                if await request.is_disconnected():
                    interrupted = True
                    break
                if chunk.delta:
                    collected.append(chunk.delta)
                    yield format_sse_event("delta", {"delta": chunk.delta})
                if chunk.usage is not None:
                    final_usage = chunk.usage
                    yield format_sse_event("usage", final_usage.model_dump())

            if not interrupted:
                saved = await message_service.create_message(
                    project_id,
                    MessageCreate(
                        role=MessageRole.ASSISTANT,
                        content="".join(collected),
                        model=resolved_model,
                    ),
                    is_partial=False,
                    input_tokens=final_usage.input_tokens if final_usage else None,
                    output_tokens=final_usage.output_tokens if final_usage else None,
                    cost_usd=final_usage.cost_usd if final_usage else None,
                )
                yield format_sse_event("done", {"message_id": str(saved.id), "is_partial": False})
        except asyncio.CancelledError:
            interrupted = True
            raise
        except LLMError as exc:
            yield format_sse_event(
                "error",
                {
                    "code": exc.code,
                    "message": exc.message,
                    "provider": exc.provider,
                    "model": exc.model,
                    "retryable": exc.retryable,
                },
            )
        finally:
            if interrupted and collected:
                await message_service.create_message(
                    project_id,
                    MessageCreate(
                        role=MessageRole.ASSISTANT,
                        content="".join(collected),
                        model=resolved_model,
                    ),
                    is_partial=True,
                    input_tokens=final_usage.input_tokens if final_usage else None,
                    output_tokens=final_usage.output_tokens if final_usage else None,
                    cost_usd=final_usage.cost_usd if final_usage else None,
                )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
