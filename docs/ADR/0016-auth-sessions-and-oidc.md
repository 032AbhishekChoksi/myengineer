# ADR 0016: Authentication, Sessions, and OIDC Library Choice

## Status
Accepted

## Context
Server mode requires password hashing, opaque sessions with CSRF protection, TOTP MFA, scoped API tokens, short-lived WebSocket tickets, and optional OIDC SSO.

## Decision
- **Password Hashing:** `argon2-cffi` (Argon2id, `time_cost=3, memory_cost=65536, parallelism=4`) with a precomputed dummy hash for timing-safe unknown-user verification.
- **OIDC / JWKS:** `PyJWT` (`pyjwt[crypto]`) with a custom `JWKSCache` routed through `SafeFetcher` rather than `authlib` so all outbound JWKS HTTP requests inherit SSRF/IP-pinning protections and minimal dependency surface.
- **MFA:** `pyotp` for RFC 6238 TOTP with SHA-256 hashed single-use recovery codes.
