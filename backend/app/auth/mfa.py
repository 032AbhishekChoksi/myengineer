"""TOTP Multi-Factor Authentication (MFA) with hashed recovery codes."""

from __future__ import annotations

import secrets

import pyotp

from app.auth.tokens import hash_token


def generate_totp_secret() -> str:
    """Generate a base32 TOTP secret."""
    return str(pyotp.random_base32())


def get_totp_uri(secret: str, email: str, issuer: str = "MyEngineer") -> str:
    """Return an otpauth:// provisioning URI for authenticator apps."""
    totp = pyotp.TOTP(secret)
    return str(totp.provisioning_uri(name=email, issuer_name=issuer))


def verify_totp_code(secret: str, code: str) -> bool:
    """Verify a 6-digit TOTP code with +-1 step tolerance."""
    cleaned = code.strip().replace(" ", "")
    if not cleaned.isdigit() or len(cleaned) != 6:
        return False
    totp = pyotp.TOTP(secret)
    return bool(totp.verify(cleaned, valid_window=1))


def generate_recovery_codes(count: int = 8) -> tuple[list[str], list[str]]:
    """Return (plaintext_codes_to_show_once, hashed_codes_for_storage)."""
    plain: list[str] = []
    hashed: list[str] = []
    for _ in range(count):
        code = f"{secrets.token_hex(3)}-{secrets.token_hex(3)}"
        plain.append(code)
        hashed.append(hash_token(code))
    return plain, hashed


def consume_recovery_code(code: str, hashed_codes: list[str]) -> tuple[bool, list[str]]:
    """Verify and consume a single-use recovery code. Returns (matched, remaining_hashes)."""
    digest = hash_token(code.strip().lower())
    remaining: list[str] = []
    matched = False
    for h in hashed_codes:
        if not matched and h == digest:
            matched = True
            continue
        remaining.append(h)
    return matched, remaining
