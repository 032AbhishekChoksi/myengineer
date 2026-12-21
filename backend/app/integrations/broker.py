"""Host-side CredentialBroker with non-serializable ephemeral CredentialLease."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.db.models import Connection
from app.errors import BadRequestError, NotFoundError
from app.security.keys import KeyProvider, decrypt_envelope


class CredentialLeaseError(TypeError):
    """Raised if code attempts to serialize or stringify a CredentialLease."""


class CredentialLease:
    """Ephemeral host-side credential handle that refuses serialization or logging."""

    def __init__(self, *, token: str, provider: str, connection_id: uuid.UUID) -> None:
        self._token = token
        self.provider = provider
        self.connection_id = connection_id

    def get_secret_for_host_call(self) -> str:
        """Return the raw token solely for host-side API/subprocess use."""
        return self._token

    def __str__(self) -> str:
        return "[CredentialLease:REDACTED]"

    def __repr__(self) -> str:
        return f"<CredentialLease provider={self.provider} REDACTED>"

    def __reduce__(self) -> tuple[object, ...]:
        raise CredentialLeaseError("CredentialLease cannot be pickled or serialized")

    def __json__(self) -> str:
        raise CredentialLeaseError("CredentialLease cannot be JSON-serialized")


class CredentialBroker:
    """Decrypts Connection credentials only inside a host-side async context manager."""

    def __init__(
        self,
        session: AsyncSession,
        key_provider: KeyProvider,
        audit: AuditService | None = None,
    ) -> None:
        self._session = session
        self._kp = key_provider
        self._audit = audit or AuditService(session)

    @asynccontextmanager
    async def lease(
        self,
        connection_id: uuid.UUID,
        *,
        purpose: str,
        actor_id: uuid.UUID | None = None,
    ) -> AsyncIterator[CredentialLease]:
        conn = await self._session.get(Connection, connection_id)
        if conn is None:
            raise NotFoundError(f"Connection '{connection_id}' not found")
        if conn.status != "active":
            raise BadRequestError(
                f"Connection '{connection_id}' is {conn.status}",
                code="connection_inactive",
            )
        token = decrypt_envelope(
            conn.encrypted_credentials,
            self._kp,
            aad=f"connection:{conn.id}:{conn.provider}",
        )
        await self._audit.log(
            action="credential.lease",
            resource_type="connection",
            resource_id=str(conn.id),
            actor_id=actor_id,
            org_id=conn.org_id,
            metadata={"provider": conn.provider, "purpose": purpose},
        )
        yield CredentialLease(token=token, provider=conn.provider, connection_id=conn.id)
