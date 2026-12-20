"""Message persistence and cursor-paginated retrieval service."""

from __future__ import annotations

import base64
import uuid
from datetime import datetime

from sqlalchemy import and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.models import Message, Project, utcnow
from app.errors import BadRequestError, NotFoundError
from app.schemas.message import MessageCreate, MessagePageResponse, MessageResponse


def _to_response(msg: Message) -> MessageResponse:
    return MessageResponse(
        id=msg.id,
        project_id=msg.project_id,
        role=msg.role,
        content=msg.content,
        model=msg.model,
        is_partial=msg.is_partial,
        input_tokens=msg.input_tokens,
        output_tokens=msg.output_tokens,
        cost_usd=msg.cost_usd,
        created_at=msg.created_at,
    )


def _encode_cursor(created_at: datetime, message_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{message_id}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        ts_str, id_str = raw.split("|", 1)
        return datetime.fromisoformat(ts_str), uuid.UUID(id_str)
    except Exception as exc:
        raise BadRequestError("Invalid pagination cursor", code="invalid_cursor") from exc


class MessageService:
    """Service for creating and listing project chat messages."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _ensure_project_exists(self, project_id: uuid.UUID) -> None:
        project = await self._session.get(Project, project_id)
        if project is None:
            raise NotFoundError(f"Project '{project_id}' not found")

    async def create_message(
        self,
        project_id: uuid.UUID,
        payload: MessageCreate,
        *,
        is_partial: bool = False,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_usd: float | None = None,
    ) -> MessageResponse:
        """Persist a new message in the specified project."""
        await self._ensure_project_exists(project_id)

        msg = Message(
            project_id=project_id,
            role=payload.role.value,
            content=payload.content,
            model=payload.model,
            is_partial=is_partial,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            created_at=utcnow(),
        )
        self._session.add(msg)
        await self._session.commit()
        await self._session.refresh(msg)
        return _to_response(msg)

    async def list_messages(
        self,
        project_id: uuid.UUID,
        *,
        cursor: str | None = None,
        limit: int = 50,
    ) -> MessagePageResponse:
        """Return cursor-paginated messages in chronological order."""
        await self._ensure_project_exists(project_id)
        bounded_limit = max(1, min(limit, 200))

        stmt = select(Message).where(Message.project_id == project_id)
        if cursor is not None:
            cursor_ts, cursor_id = _decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    Message.created_at > cursor_ts,  # type: ignore[arg-type]
                    and_(
                        Message.created_at == cursor_ts,  # type: ignore[arg-type]
                        Message.id > cursor_id,  # type: ignore[arg-type]
                    ),
                )
            )

        stmt = stmt.order_by(
            Message.created_at.asc(),  # type: ignore[attr-defined]
            Message.id.asc(),  # type: ignore[attr-defined]
        ).limit(bounded_limit + 1)

        result = await self._session.execute(stmt)
        rows = list(result.scalars().all())
        has_more = len(rows) > bounded_limit
        page_rows = rows[:bounded_limit]

        next_cursor: str | None = None
        if has_more and page_rows:
            last = page_rows[-1]
            next_cursor = _encode_cursor(last.created_at, last.id)

        return MessagePageResponse(
            items=[_to_response(m) for m in page_rows],
            next_cursor=next_cursor,
            has_more=has_more,
        )
