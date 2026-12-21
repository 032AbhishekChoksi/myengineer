"""Argon2id password hashing, policy validation, and constant-time verification."""

from __future__ import annotations

from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.config import Settings
from app.errors import BadRequestError

MIN_PASSWORD_LENGTH = 12


class PasswordPolicyError(BadRequestError):
    """Raised when a password fails length or breached-password policy."""

    def __init__(self, message: str) -> None:
        super().__init__(message=message, code="weak_password")


class PasswordService:
    """Argon2id password service with timing-safe unknown-user verification."""

    def __init__(
        self,
        *,
        time_cost: int = 3,
        memory_cost: int = 65536,
        parallelism: int = 4,
        breached_passwords_file: Path | None = None,
    ) -> None:
        self._hasher = PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=parallelism,
        )
        # Precomputed dummy hash so missing-user login does full Argon2id work
        self._dummy_hash = self._hasher.hash("myengineer-dummy-constant-time-password")
        self._breached: set[str] | None = None
        self._breached_file = breached_passwords_file

    @classmethod
    def from_settings(cls, settings: Settings) -> PasswordService:
        return cls(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost,
            parallelism=settings.argon2_parallelism,
            breached_passwords_file=settings.breached_passwords_file,
        )

    def _load_breached(self) -> set[str]:
        if self._breached is not None:
            return self._breached
        loaded: set[str] = set()
        if self._breached_file and self._breached_file.is_file():
            for line in self._breached_file.read_text(
                encoding="utf-8", errors="ignore"
            ).splitlines():
                cleaned = line.strip().lower()
                if cleaned:
                    loaded.add(cleaned)
        self._breached = loaded
        return self._breached

    def validate_policy(self, password: str) -> None:
        """Enforce length-based policy (>=12 chars) and optional offline breached list."""
        if len(password) < MIN_PASSWORD_LENGTH:
            raise PasswordPolicyError(
                f"Password must be at least {MIN_PASSWORD_LENGTH} characters long"
            )
        if len(password) > 1024:
            raise PasswordPolicyError("Password exceeds maximum length of 1024 characters")
        if password.strip().lower() in self._load_breached():
            raise PasswordPolicyError("Password appears in the offline breached-password list")

    def hash_password(self, password: str) -> str:
        """Validate policy and return an Argon2id hash."""
        self.validate_policy(password)
        return self._hasher.hash(password)

    def verify_password(self, password: str, password_hash: str | None) -> bool:
        """Verify password against hash, running dummy verification if hash is None."""
        target = password_hash or self._dummy_hash
        try:
            ok = self._hasher.verify(target, password)
        except VerifyMismatchError:
            return False
        except Exception:
            return False
        return bool(ok and password_hash is not None)

    def needs_rehash(self, password_hash: str) -> bool:
        return self._hasher.check_needs_rehash(password_hash)
