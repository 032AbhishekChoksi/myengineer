"""Phase 8 unit & API tests: auth, timing, MFA, OIDC, tokens, WS tickets, authz, route coverage."""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pyotp
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.auth.mfa import (
    consume_recovery_code,
    generate_recovery_codes,
    generate_totp_secret,
    verify_totp_code,
)
from app.auth.oidc import JWKSCache, OIDCClient, OIDCError, generate_pkce_pair
from app.auth.passwords import PasswordPolicyError, PasswordService
from app.auth.rate_limit import RateLimiter
from app.auth.service import AuthService
from app.authz.policy import Principal, Resource, can
from app.config import Settings
from app.main import create_app
from app.research.fetch.fetcher import SafeFetcher

_PUBLIC_ROUTES = {
    ("GET", "/healthz"),
    ("GET", "/readyz"),
    ("GET", "/metrics"),
    ("GET", "/api/health"),
    ("GET", "/api/version"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
    ("GET", "/api/auth/me"),
    ("POST", "/api/integrations/github/webhook"),
    ("GET", "/openapi.json"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
}


def test_every_fastapi_route_has_explicit_authz_or_is_public(tmp_path: Path) -> None:
    settings = Settings(
        app_env="test", data_dir=tmp_path, database_url=f"sqlite+aiosqlite:///{tmp_path / 'r.db'}"
    )
    app = create_app(settings)
    missing: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods or ():
            if method in {"HEAD", "OPTIONS"}:
                continue
            if (method, route.path) in _PUBLIC_ROUTES:
                continue
            has_perm = any(
                getattr(dep.call, "_required_permission", None) is not None
                for dep in route.dependant.dependencies
            )
            if not has_perm:
                missing.append(f"{method} {route.path}")
    assert not missing, f"Routes missing require_permission(): {missing}"


def test_authz_can_choke_point_matrix() -> None:
    org_a = uuid.uuid4()
    org_b = uuid.uuid4()
    viewer = Principal(user_id=uuid.uuid4(), org_id=org_a, org_role="viewer", auth_method="session")
    member = Principal(user_id=uuid.uuid4(), org_id=org_a, org_role="member", auth_method="session")
    read_tok = Principal(
        user_id=uuid.uuid4(),
        org_id=org_a,
        org_role="owner",
        scopes=frozenset({"read"}),
        auth_method="token",
    )

    assert not can(None, "projects.read").allow
    assert can(viewer, "projects.read", Resource("project", org_id=org_a)).allow
    assert not can(viewer, "tasks.create", Resource("project", org_id=org_a)).allow
    assert not can(viewer, "tasks.approve", Resource("project", org_id=org_a)).allow
    assert can(member, "tasks.create", Resource("project", org_id=org_a)).allow
    assert not can(member, "projects.read", Resource("project", org_id=org_b)).allow
    assert not can(member, "admin.audit").allow
    assert not can(read_tok, "tasks.create", Resource("project", org_id=org_a)).allow


def test_password_policy_and_timing_safety() -> None:
    svc = PasswordService(time_cost=1, memory_cost=8192, parallelism=1)
    with pytest.raises(PasswordPolicyError):
        svc.hash_password("short")

    h = svc.hash_password("correct-horse-battery-staple")
    assert svc.verify_password("correct-horse-battery-staple", h)
    assert not svc.verify_password("wrong-password-123456", h)

    # Timing delta between unknown user (None hash) and wrong password should be small
    t0 = time.perf_counter()
    svc.verify_password("wrong-password-123456", None)
    d_unknown = time.perf_counter() - t0

    t1 = time.perf_counter()
    svc.verify_password("wrong-password-123456", h)
    d_known = time.perf_counter() - t1

    assert abs(d_unknown - d_known) < 0.25


def test_mfa_totp_and_recovery_codes() -> None:
    secret = generate_totp_secret()
    code = pyotp.TOTP(secret).now()
    assert verify_totp_code(secret, code)
    assert not verify_totp_code(secret, "000000")

    plain, hashed = generate_recovery_codes(4)
    ok, rem = consume_recovery_code(plain[0], hashed)
    assert ok and len(rem) == 3
    ok2, _ = consume_recovery_code(plain[0], rem)
    assert not ok2


async def test_oidc_pkce_and_jwks_verification() -> None:
    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 32 and len(challenge) >= 32

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    pub_jwk["kid"] = "key-1"

    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json={"keys": [pub_jwk]}))
    settings = Settings(
        oidc_enabled=True,
        oidc_issuer="https://idp.example.com",
        oidc_client_id="myeng-web",
        oidc_jwks_url="https://idp.example.com/.well-known/jwks.json",
    )

    async def _fake_resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    client = OIDCClient(
        settings,
        jwks_cache=JWKSCache(
            settings.oidc_jwks_url or "",
            fetcher=SafeFetcher(
                respect_robots=False,
                min_domain_interval_s=0.0,
                resolver=_fake_resolver,
                transport=transport,
            ),
        ),
    )

    now = datetime.now(UTC)
    good_token = jwt.encode(
        {
            "sub": "u-123",
            "iss": "https://idp.example.com",
            "aud": "myeng-web",
            "nonce": "n-1",
            "email": "alice@example.com",
            "email_verified": True,
            "roles": ["admin"],
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "key-1"},
    )
    claims = await client.verify_id_token(good_token, expected_nonce="n-1")
    assert claims.sub == "u-123"
    assert claims.role == "admin"
    assert claims.email_verified is True

    with pytest.raises(OIDCError, match="nonce"):
        await client.verify_id_token(good_token, expected_nonce="wrong-nonce")


async def test_session_csrf_api_token_and_ws_ticket_flows(tmp_path: Path) -> None:
    db_path = tmp_path / "auth_flow.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    settings = Settings(
        app_env="test",
        app_mode="server",
        data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{db_path}",
        redis_url="redis://localhost:6379/0",
        session_cookie_secure=False,  # overridden only for HTTP test client
        cors_origins=["http://testserver"],
        master_key=None,
    )
    # Bypass server startup check for in-memory SQLite test client
    app = create_app(
        Settings(
            app_env="test",
            app_mode="local",
            data_dir=tmp_path,
            database_url=f"sqlite+aiosqlite:///{db_path}",
        )
    )
    app.state.settings.app_mode = "server"
    app.state.settings.cors_origins = ["http://testserver"]

    async with sf() as session:
        svc = AuthService(session=session, settings=app.state.settings)
        await svc.bootstrap_admin(email="admin@example.com", password="very-strong-password-123")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Unauthenticated request denied
        r_unauth = await client.get("/api/projects")
        assert r_unauth.status_code == 401

        # Login
        r_login = await client.post(
            "/api/auth/login",
            json={"email": "admin@example.com", "password": "very-strong-password-123"},
        )
        assert r_login.status_code == 200
        csrf = r_login.json()["csrf_token"]

        # Unsafe POST without CSRF fails
        r_no_csrf = await client.post("/api/projects", json={"name": "p1"})
        assert r_no_csrf.status_code == 403

        # Unsafe POST with CSRF succeeds
        r_ok = await client.post(
            "/api/projects",
            json={"name": "p1"},
            headers={"X-CSRF-Token": csrf, "Origin": "http://testserver"},
        )
        assert r_ok.status_code == 201
        proj_id = r_ok.json()["id"]

        # Create scoped read API token
        r_tok = await client.post(
            "/api/tokens",
            json={"name": "ci-read", "scopes": ["read"]},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_tok.status_code == 201
        raw_tok = r_tok.json()["token"]
        assert raw_tok.startswith("myeng_")

        # Create WS ticket
        r_ws = await client.post(
            "/api/auth/ws-ticket",
            json={"resource_type": "project", "resource_id": proj_id},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_ws.status_code == 200
        assert r_ws.json()["ticket"].startswith("wst_")

    # Bearer token works without cookies/CSRF for read, blocked for write
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as tok_client:
        r_list = await tok_client.get(
            "/api/projects", headers={"Authorization": f"Bearer {raw_tok}"}
        )
        assert r_list.status_code == 200
        r_write = await tok_client.post(
            "/api/projects",
            json={"name": "p2"},
            headers={"Authorization": f"Bearer {raw_tok}"},
        )
        assert r_write.status_code == 403

    await app.state.engine.dispose()
    await engine.dispose()


async def test_rate_limiter_atomic_concurrency() -> None:
    import asyncio

    rl = RateLimiter()
    results = await asyncio.gather(
        *[rl.check("bucket1", capacity=5, refill_per_s=0.001) for _ in range(12)]
    )
    allowed = sum(1 for r in results if r.allowed)
    denied = sum(1 for r in results if not r.allowed)
    assert allowed == 5
    assert denied == 7
    assert any(r.retry_after_s >= 1 for r in results if not r.allowed)
