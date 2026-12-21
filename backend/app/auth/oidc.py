"""OIDC Authorization Code + PKCE + JWKS verification using PyJWT."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import jwt

from app.config import Settings
from app.errors import BadRequestError
from app.research.fetch.fetcher import SafeFetcher


class OIDCError(BadRequestError):
    """Raised when OIDC authentication or token validation fails."""

    def __init__(self, message: str, code: str = "oidc_error") -> None:
        super().__init__(message=message, code=code)


@dataclass(frozen=True)
class OIDCClaims:
    """Validated identity claims extracted from an OIDC ID token."""

    sub: str
    issuer: str
    email: str | None
    email_verified: bool
    name: str
    role: str


def generate_pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge_S256)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class JWKSCache:
    """Caches JWKS keys with TTL and automatic refresh on unknown kid (key rotation)."""

    def __init__(
        self,
        jwks_url: str,
        *,
        ttl_s: int = 300,
        fetcher: SafeFetcher | None = None,
    ) -> None:
        self._jwks_url = jwks_url
        self._ttl_s = ttl_s
        self._fetcher = fetcher or SafeFetcher(
            respect_robots=False,
            min_domain_interval_s=0.0,
        )
        self._keys: dict[str, Any] = {}
        self._fetched_at: float = 0.0

    async def _fetch(self) -> dict[str, Any]:
        doc = await self._fetcher.fetch(self._jwks_url)
        data = json.loads(doc.data.decode("utf-8"))
        keys: dict[str, Any] = {}
        for jwk_dict in data.get("keys", []):
            kid = jwk_dict.get("kid")
            if kid:
                keys[str(kid)] = jwt.PyJWK.from_dict(jwk_dict).key
        self._keys = keys
        self._fetched_at = time.monotonic()
        return keys

    async def get_signing_key(self, kid: str | None) -> Any:
        now = time.monotonic()
        if not self._keys or (now - self._fetched_at) > self._ttl_s:
            await self._fetch()
        if kid and kid in self._keys:
            return self._keys[kid]
        # Force refresh once on unknown kid to support key rotation
        await self._fetch()
        if kid and kid in self._keys:
            return self._keys[kid]
        if not kid and len(self._keys) == 1:
            return next(iter(self._keys.values()))
        raise OIDCError(f"Signing key '{kid}' not found in JWKS")


class OIDCClient:
    """OIDC client handling authorization URLs, code exchange, and ID token validation."""

    def __init__(
        self,
        settings: Settings,
        *,
        jwks_cache: JWKSCache | None = None,
    ) -> None:
        self._settings = settings
        self._jwks = jwks_cache or (
            JWKSCache(settings.oidc_jwks_url) if settings.oidc_jwks_url else None
        )

    def build_authorize_url(
        self,
        *,
        authorize_endpoint: str,
        redirect_uri: str,
        state: str,
        nonce: str,
        code_challenge: str,
    ) -> str:
        if not self._settings.oidc_client_id:
            raise OIDCError("OIDC client_id not configured")
        params = {
            "response_type": "code",
            "client_id": self._settings.oidc_client_id,
            "redirect_uri": redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{authorize_endpoint}?{urlencode(params)}"

    async def verify_id_token(self, id_token: str, *, expected_nonce: str) -> OIDCClaims:
        """Validate signature via JWKS, issuer, audience, expiry, and nonce."""
        if not self._settings.oidc_issuer or not self._settings.oidc_client_id:
            raise OIDCError("OIDC issuer/client_id not configured")
        if self._jwks is None:
            raise OIDCError("OIDC JWKS URL not configured")

        try:
            header = jwt.get_unverified_header(id_token)
            signing_key = await self._jwks.get_signing_key(header.get("kid"))
            payload = jwt.decode(
                id_token,
                signing_key,
                algorithms=["RS256", "ES256", "PS256"],
                audience=self._settings.oidc_client_id,
                issuer=self._settings.oidc_issuer,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError as exc:
            raise OIDCError(f"Invalid OIDC ID token: {exc}") from exc

        if payload.get("nonce") != expected_nonce:
            raise OIDCError("OIDC nonce mismatch")

        roles_raw = payload.get(self._settings.oidc_role_claim, [])
        roles = [str(r) for r in roles_raw] if isinstance(roles_raw, list) else [str(roles_raw)]
        mapped_role = "admin" if self._settings.oidc_admin_role in roles else "member"

        return OIDCClaims(
            sub=str(payload["sub"]),
            issuer=str(payload["iss"]),
            email=str(payload["email"]) if payload.get("email") else None,
            email_verified=bool(payload.get("email_verified", False)),
            name=str(payload.get("name") or payload.get("email") or payload["sub"]),
            role=mapped_role,
        )
