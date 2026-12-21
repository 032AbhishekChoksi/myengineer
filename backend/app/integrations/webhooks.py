"""GitHub webhook HMAC-SHA256 verification and replay protection."""

from __future__ import annotations

import hashlib
import hmac

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import InboundWebhookDelivery, utcnow
from app.errors import BadRequestError

ALLOWED_WEBHOOK_EVENTS = frozenset({"issues", "issue_comment", "pull_request", "check_run"})
MAX_WEBHOOK_PAYLOAD_BYTES = 1024 * 1024  # 1 MB


def verify_github_signature(
    secret: str, payload_bytes: bytes, signature_header: str | None
) -> bool:
    """Constant-time HMAC-SHA256 verification of X-Hub-Signature-256."""
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = (
        "sha256=" + hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    )
    return hmac.compare_digest(expected, signature_header.strip())


async def record_webhook_delivery(
    session: AsyncSession,
    *,
    delivery_id: str,
    event_type: str,
    provider: str = "github",
) -> None:
    """Reject duplicate/replayed delivery IDs and disallowed event types."""
    if event_type not in ALLOWED_WEBHOOK_EVENTS:
        raise BadRequestError(
            f"Webhook event '{event_type}' is not allowlisted", code="event_not_allowed"
        )
    existing = await session.get(InboundWebhookDelivery, delivery_id)
    if existing is not None:
        raise BadRequestError(f"Duplicate webhook delivery '{delivery_id}'", code="webhook_replay")
    session.add(
        InboundWebhookDelivery(
            delivery_id=delivery_id,
            provider=provider,
            event_type=event_type,
            received_at=utcnow(),
        )
    )
    await session.commit()
