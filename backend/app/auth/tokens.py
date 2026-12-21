"""Cryptographic token generation and hashing for sessions, API tokens, and WS tickets."""

from __future__ import annotations

import hashlib
import hmac
import secrets

API_TOKEN_PREFIX = "myeng_"  # noqa: S105


def hash_token(raw_token: str) -> str:
    """Return hex SHA-256 digest of a raw bearer/session/ticket token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_compare(a: str, b: str) -> bool:
    """Compare two strings in constant time."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def generate_session_token() -> tuple[str, str]:
    """Generate (raw_token, token_hash) for an opaque server-side session."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


def generate_csrf_token() -> tuple[str, str]:
    """Generate (raw_csrf, csrf_hash) for double-submit CSRF protection."""
    raw = secrets.token_urlsafe(24)
    return raw, hash_token(raw)


def generate_api_token() -> tuple[str, str, str]:
    """Generate (raw_token, display_prefix, token_hash) for a prefixed API token."""
    secret_part = secrets.token_urlsafe(32)
    raw = f"{API_TOKEN_PREFIX}{secret_part}"
    prefix = raw[:14]
    return raw, prefix, hash_token(raw)


def generate_ws_ticket() -> tuple[str, str]:
    """Generate (raw_ticket, ticket_hash) for a short-lived one-time WS ticket."""
    raw = f"wst_{secrets.token_urlsafe(24)}"
    return raw, hash_token(raw)


def generate_invite_token() -> tuple[str, str]:
    """Generate (raw_invite_token, token_hash)."""
    raw = f"inv_{secrets.token_urlsafe(24)}"
    return raw, hash_token(raw)
