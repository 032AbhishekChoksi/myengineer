"""Authentication service: login, lockout, sessions, MFA, API tokens, WS tickets, and bootstrap."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.auth.mfa import (
    consume_recovery_code,
    generate_recovery_codes,
    generate_totp_secret,
    get_totp_uri,
    verify_totp_code,
)
from app.auth.passwords import PasswordService
from app.auth.tokens import (
    generate_api_token,
    generate_csrf_token,
    generate_session_token,
    generate_ws_ticket,
)
from app.authz.deps import ForbiddenError, UnauthorizedError
from app.config import Settings
from app.db.models import (
    ApiToken,
    Membership,
    MfaCredential,
    Organization,
    User,
    WsTicket,
    utcnow,
)
from app.db.models import Session as UserSession
from app.errors import BadRequestError, ConflictError, NotFoundError
from app.security.keys import KeyProvider, LocalKeyProvider, decrypt_envelope, encrypt_envelope


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class AuthService:
    """Manages local users, sessions, lockout, MFA, API tokens, and WS tickets."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        passwords: PasswordService | None = None,
        key_provider: KeyProvider | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._passwords = passwords or PasswordService.from_settings(settings)
        self._key_provider = key_provider or LocalKeyProvider.from_settings(settings)

    async def bootstrap_admin(
        self,
        *,
        email: str,
        password: str,
        display_name: str = "Admin",
        org_name: str = "Default Organization",
    ) -> tuple[User, Organization]:
        """Create the initial superadmin user and default organization (idempotent check)."""
        cleaned_email = email.strip().lower()
        existing = (
            await self._session.execute(select(User).where(User.email == cleaned_email))
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(f"User '{cleaned_email}' already exists")

        pw_hash = self._passwords.hash_password(password)
        now = utcnow()
        org = Organization(name=org_name, slug=f"org-{uuid.uuid4().hex[:8]}", created_at=now)
        user = User(
            email=cleaned_email,
            display_name=display_name,
            password_hash=pw_hash,
            is_active=True,
            is_superadmin=True,
            created_at=now,
            updated_at=now,
        )
        self._session.add(org)
        self._session.add(user)
        await self._session.flush()
        self._session.add(Membership(org_id=org.id, user_id=user.id, role="owner", created_at=now))
        await self._session.commit()
        await self._session.refresh(user)
        await self._session.refresh(org)
        return user, org

    async def register_user(
        self,
        *,
        email: str,
        password: str,
        display_name: str = "",
    ) -> User:
        """Register a user when registration_mode is open."""
        if self._settings.registration_mode == "closed":
            raise ForbiddenError("Registration is closed")
        cleaned_email = email.strip().lower()
        existing = (
            await self._session.execute(select(User).where(User.email == cleaned_email))
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("Email is already registered")

        pw_hash = self._passwords.hash_password(password)
        now = utcnow()
        user = User(
            email=cleaned_email,
            display_name=display_name or cleaned_email.split("@", 1)[0],
            password_hash=pw_hash,
            is_active=True,
            is_superadmin=False,
            created_at=now,
            updated_at=now,
        )
        self._session.add(user)
        await self._session.flush()
        org = Organization(
            name=f"{user.display_name}'s Org", slug=f"org-{uuid.uuid4().hex[:8]}", created_at=now
        )
        self._session.add(org)
        await self._session.flush()
        self._session.add(Membership(org_id=org.id, user_id=user.id, role="owner", created_at=now))
        await self._session.commit()
        await self._session.refresh(user)
        return user

    async def authenticate_and_create_session(
        self,
        *,
        email: str,
        password: str,
        mfa_code: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[User, UserSession, str, str]:
        """Verify credentials in timing-safe manner and return session + tokens."""
        cleaned_email = email.strip().lower()
        user = (
            await self._session.execute(select(User).where(User.email == cleaned_email))
        ).scalar_one_or_none()

        now = utcnow()
        if user is not None and user.locked_until is not None and _as_utc(user.locked_until) > now:
            # Still run dummy verify so timing matches invalid-password path
            self._passwords.verify_password(password, None)
            raise UnauthorizedError("Invalid credentials or account temporarily locked")

        ok = self._passwords.verify_password(password, user.password_hash if user else None)
        if not ok or user is None or not user.is_active:
            if user is not None:
                user.failed_login_attempts += 1
                if user.failed_login_attempts >= 5:
                    backoff_s = min(900, 15 * (2 ** (user.failed_login_attempts - 5)))
                    user.locked_until = now + timedelta(seconds=backoff_s)
                user.updated_at = now
                self._session.add(user)
                await self._session.commit()
            raise UnauthorizedError("Invalid credentials or account temporarily locked")

        # Check MFA if enabled
        if user.mfa_enabled:
            if not mfa_code:
                raise UnauthorizedError("MFA code required", code="mfa_required")
            cred = await self._session.get(MfaCredential, user.id)
            if cred is None:
                raise UnauthorizedError("MFA configuration missing")
            secret = decrypt_envelope(
                cred.secret_encrypted,
                self._key_provider,
                aad=f"mfa:{user.id}",
            )
            if not verify_totp_code(secret, mfa_code):
                matched, remaining = consume_recovery_code(mfa_code, list(cred.recovery_codes_json))
                if not matched:
                    raise UnauthorizedError("Invalid MFA code")
                cred.recovery_codes_json = remaining
                self._session.add(cred)

        # Reset failed attempts
        user.failed_login_attempts = 0
        user.locked_until = None
        user.updated_at = now
        self._session.add(user)

        raw_tok, tok_hash = generate_session_token()
        raw_csrf, csrf_hash = generate_csrf_token()
        sess = UserSession(
            user_id=user.id,
            token_hash=tok_hash,
            csrf_token_hash=csrf_hash,
            ip_address=ip_address,
            user_agent=user_agent[:512] if user_agent else None,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(seconds=self._settings.session_abs_ttl_s),
        )
        self._session.add(sess)
        await self._session.commit()
        await self._session.refresh(sess)
        return user, sess, raw_tok, raw_csrf

    async def revoke_session(self, session_id: uuid.UUID, user_id: uuid.UUID) -> None:
        sess = await self._session.get(UserSession, session_id)
        if sess is None or sess.user_id != user_id:
            raise NotFoundError("Session not found")
        sess.revoked_at = utcnow()
        self._session.add(sess)
        await self._session.commit()

    async def revoke_all_sessions(self, user_id: uuid.UUID) -> int:
        rows = (
            (
                await self._session.execute(
                    select(UserSession).where(
                        UserSession.user_id == user_id,
                        UserSession.revoked_at.is_(None),  # type: ignore[union-attr]
                    )
                )
            )
            .scalars()
            .all()
        )
        now = utcnow()
        for r in rows:
            r.revoked_at = now
            self._session.add(r)
        await self._session.commit()
        return len(rows)

    async def setup_mfa(self, user: User) -> tuple[str, str, list[str]]:
        """Enroll TOTP MFA and return (secret, otpauth_uri, recovery_codes)."""
        secret = generate_totp_secret()
        uri = get_totp_uri(secret, user.email)
        plain_codes, hashed_codes = generate_recovery_codes()
        _, encrypted = encrypt_envelope(secret, self._key_provider, aad=f"mfa:{user.id}")

        existing = await self._session.get(MfaCredential, user.id)
        if existing is None:
            existing = MfaCredential(
                user_id=user.id,
                secret_encrypted=encrypted,
                recovery_codes_json=hashed_codes,
                created_at=utcnow(),
            )
        else:
            existing.secret_encrypted = encrypted
            existing.recovery_codes_json = hashed_codes
        self._session.add(existing)
        user.mfa_enabled = True
        user.updated_at = utcnow()
        self._session.add(user)
        await self._session.commit()
        return secret, uri, plain_codes

    async def create_api_token(
        self,
        *,
        user_id: uuid.UUID,
        org_id: uuid.UUID,
        name: str,
        scopes: list[str],
        expires_in_days: int | None = None,
    ) -> tuple[ApiToken, str]:
        valid_scopes = {"read", "write", "admin"}
        cleaned_scopes = [s for s in scopes if s in valid_scopes] or ["read"]
        raw, prefix, tok_hash = generate_api_token()
        now = utcnow()
        expires_at = (
            now + timedelta(days=expires_in_days)
            if expires_in_days and expires_in_days > 0
            else None
        )
        row = ApiToken(
            user_id=user_id,
            org_id=org_id,
            name=name.strip(),
            prefix=prefix,
            token_hash=tok_hash,
            scopes_json=cleaned_scopes,
            expires_at=expires_at,
            created_at=now,
        )
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return row, raw

    async def create_ws_ticket(
        self,
        *,
        user_id: uuid.UUID,
        resource_type: str,
        resource_id: uuid.UUID,
        ttl_s: int = 30,
    ) -> str:
        if resource_type not in {"task", "project"}:
            raise BadRequestError("Invalid WebSocket resource_type")
        capped_ttl = max(5, min(ttl_s, 30))
        raw, tok_hash = generate_ws_ticket()
        now = utcnow()
        row = WsTicket(
            user_id=user_id,
            token_hash=tok_hash,
            resource_type=resource_type,
            resource_id=resource_id,
            expires_at=now + timedelta(seconds=capped_ttl),
            created_at=now,
        )
        self._session.add(row)
        await self._session.commit()
        return raw
