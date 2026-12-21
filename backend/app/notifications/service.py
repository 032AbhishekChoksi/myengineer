"""Notification dispatcher with HMAC-signed outbound webhooks via SafeFetcher and dead-lettering."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import NotificationChannel, NotificationDelivery, utcnow
from app.research.fetch.fetcher import SafeFetcher
from app.security.redactor import Redactor


def sign_webhook_payload(secret: str, payload_bytes: bytes) -> str:
    """Return X-MyEngineer-Signature header (`sha256=<hex>`)."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class NotificationService:
    """Dispatches notifications to enabled channels with retries and dead-letter tracking."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        fetcher: SafeFetcher | None = None,
        redactor: Redactor | None = None,
        max_attempts: int = 3,
    ) -> None:
        self._session = session
        self._fetcher = fetcher or SafeFetcher(respect_robots=False, min_domain_interval_s=0.0)
        self._redactor = redactor or Redactor()
        self._max_attempts = max_attempts

    async def send_webhook(
        self,
        channel: NotificationChannel,
        *,
        event_type: str,
        payload: dict[str, Any],
        signing_secret: str = "",
    ) -> NotificationDelivery:
        """Deliver an HMAC-signed webhook via SafeFetcher; dead-letter after max_attempts."""
        safe_payload: dict[str, Any] = self._redactor.redact_obj(payload)
        body_bytes = json.dumps(
            {"event": event_type, "data": safe_payload}, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")

        delivery = NotificationDelivery(
            channel_id=channel.id,
            event_type=event_type,
            payload_json=safe_payload,
            status="pending",
            attempts=0,
            created_at=utcnow(),
        )
        self._session.add(delivery)
        await self._session.flush()

        headers = {"Content-Type": "application/json"}
        if signing_secret:
            headers["X-MyEngineer-Signature"] = sign_webhook_payload(signing_secret, body_bytes)

        last_err: str | None = None
        for attempt in range(1, self._max_attempts + 1):
            delivery.attempts = attempt
            try:
                doc = await self._fetcher.request(
                    "POST", channel.target, headers=headers, content=body_bytes
                )
                if 200 <= doc.status < 300:
                    delivery.status = "sent"
                    delivery.last_error = None
                    self._session.add(delivery)
                    await self._session.commit()
                    return delivery
                last_err = f"HTTP {doc.status}"
            except Exception as exc:
                last_err = str(exc)

        delivery.status = "dead_letter"
        delivery.last_error = last_err
        self._session.add(delivery)
        await self._session.commit()
        return delivery
