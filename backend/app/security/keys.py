"""AES-256-GCM envelope encryption, KeyProvider abstraction, and online key rotation."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from cryptography.fernet import Fernet
from cryptography.fernet import InvalidToken as FernetInvalidToken
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.config import Settings
from app.db.models import KeyRecord, ProjectSecret, ProviderCredential, utcnow
from app.errors import BadRequestError


class KeyDecryptionError(BadRequestError):
    """Raised when ciphertext cannot be decrypted with available keys."""

    def __init__(self, message: str = "Failed to decrypt secret material") -> None:
        super().__init__(message=message, code="secret_decrypt_error")


class KeyProvider(Protocol):
    """Interface for wrapping and unwrapping per-secret 256-bit data encryption keys."""

    @property
    def current_key_id(self) -> str: ...

    def wrap_dek(self, dek: bytes, *, key_id: str | None = None) -> tuple[str, bytes]:
        """Wrap a 32-byte DEK and return (key_id, wrapped_dek_bytes)."""
        ...

    def unwrap_dek(self, key_id: str, wrapped_dek: bytes) -> bytes:
        """Unwrap a DEK using the specified key_id."""
        ...

    def known_key_ids(self) -> list[str]: ...


def _derive_kek(secret_bytes: bytes) -> bytes:
    """Derive a 32-byte AES-256 KEK from arbitrary key material via SHA-256."""
    return hashlib.sha256(secret_bytes).digest()


class LocalKeyProvider:
    """Env/file-backed KEK provider supporting multiple key versions for online rotation."""

    def __init__(self, keys: dict[str, bytes], current_key_id: str) -> None:
        if current_key_id not in keys:
            raise ValueError(f"current_key_id '{current_key_id}' not in keys")
        self._keys: dict[str, bytes] = {k: _derive_kek(v) for k, v in keys.items()}
        self._current_key_id = current_key_id

    @property
    def current_key_id(self) -> str:
        return self._current_key_id

    def known_key_ids(self) -> list[str]:
        return list(self._keys.keys())

    def add_key(self, key_id: str, secret_bytes: bytes, *, make_current: bool = True) -> None:
        self._keys[key_id] = _derive_kek(secret_bytes)
        if make_current:
            self._current_key_id = key_id

    def wrap_dek(self, dek: bytes, *, key_id: str | None = None) -> tuple[str, bytes]:
        kid = key_id or self._current_key_id
        kek = self._keys.get(kid)
        if kek is None:
            raise KeyDecryptionError(f"Unknown key_id '{kid}'")
        nonce = secrets.token_bytes(12)
        ct = AESGCM(kek).encrypt(nonce, dek, kid.encode("utf-8"))
        return kid, nonce + ct

    def unwrap_dek(self, key_id: str, wrapped_dek: bytes) -> bytes:
        kek = self._keys.get(key_id)
        if kek is None:
            raise KeyDecryptionError(f"Unknown key_id '{key_id}' for unwrapping DEK")
        if len(wrapped_dek) < 28:
            raise KeyDecryptionError("Malformed wrapped DEK")
        nonce, ct = wrapped_dek[:12], wrapped_dek[12:]
        try:
            return AESGCM(kek).decrypt(nonce, ct, key_id.encode("utf-8"))
        except Exception as exc:
            raise KeyDecryptionError(f"Failed to unwrap DEK with key_id '{key_id}'") from exc

    @classmethod
    def from_settings(cls, settings: Settings) -> LocalKeyProvider:
        """Build a LocalKeyProvider from env MASTER_KEY, file, or legacy secret_key_file."""
        keys: dict[str, bytes] = {}
        current_id = "local-v1"

        if settings.master_key is not None:
            raw = settings.master_key.get_secret_value().encode("utf-8")
            keys["env-v1"] = raw
            current_id = "env-v1"
        elif settings.key_provider == "file":
            key_file = settings.master_key_file
            if key_file.exists():
                raw = key_file.read_bytes().strip()
                # Support JSON-like multi-key lines `key_id:b64` or single raw key
                lines = [
                    ln.strip()
                    for ln in raw.decode("utf-8", errors="replace").splitlines()
                    if ln.strip()
                ]
                for idx, line in enumerate(lines):
                    if ":" in line and not line.startswith("gAAAAA"):
                        kid, b64 = line.split(":", 1)
                        keys[kid.strip()] = base64.urlsafe_b64decode(b64.strip())
                        current_id = kid.strip()
                    else:
                        kid = f"file-v{idx + 1}"
                        keys[kid] = line.encode("utf-8")
                        current_id = kid
            else:
                key_file.parent.mkdir(parents=True, exist_ok=True)
                generated = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
                key_file.write_text(f"file-v1:{generated}\n", encoding="utf-8")
                try:
                    os.chmod(key_file, 0o600)
                except OSError:
                    pass
                keys["file-v1"] = base64.urlsafe_b64decode(generated)
                current_id = "file-v1"

        if not keys:
            # Fallback to legacy fernet key file for local dev
            if settings.fernet_secret_key is not None:
                keys["legacy-v1"] = settings.fernet_secret_key.get_secret_value().encode("utf-8")
                current_id = "legacy-v1"
            elif settings.secret_key_file.exists():
                keys["legacy-v1"] = settings.secret_key_file.read_bytes().strip()
                current_id = "legacy-v1"
            else:
                keys["ephemeral-v1"] = secrets.token_bytes(32)
                current_id = "ephemeral-v1"

        return cls(keys=keys, current_key_id=current_id)


class FakeKMSKeyProvider:
    """KMS-style KeyProvider for testing and kms-extra integration."""

    def __init__(self, key_id: str = "kms://myengineer/default") -> None:
        self._keys: dict[str, bytes] = {key_id: secrets.token_bytes(32)}
        self._current_key_id = key_id

    @property
    def current_key_id(self) -> str:
        return self._current_key_id

    def known_key_ids(self) -> list[str]:
        return list(self._keys.keys())

    def rotate_kms_key(self, new_key_id: str) -> None:
        self._keys[new_key_id] = secrets.token_bytes(32)
        self._current_key_id = new_key_id

    def wrap_dek(self, dek: bytes, *, key_id: str | None = None) -> tuple[str, bytes]:
        kid = key_id or self._current_key_id
        kek = self._keys.get(kid)
        if kek is None:
            raise KeyDecryptionError(f"Unknown KMS key '{kid}'")
        nonce = secrets.token_bytes(12)
        ct = AESGCM(kek).encrypt(nonce, dek, kid.encode("utf-8"))
        return kid, nonce + ct

    def unwrap_dek(self, key_id: str, wrapped_dek: bytes) -> bytes:
        kek = self._keys.get(key_id)
        if kek is None:
            raise KeyDecryptionError(f"Unknown KMS key '{key_id}'")
        nonce, ct = wrapped_dek[:12], wrapped_dek[12:]
        try:
            return AESGCM(kek).decrypt(nonce, ct, key_id.encode("utf-8"))
        except Exception as exc:
            raise KeyDecryptionError("KMS unwrap failed") from exc


_ENVELOPE_PREFIX = "v1:"


def encrypt_envelope(plaintext: str, provider: KeyProvider, *, aad: str = "") -> tuple[str, str]:
    """Encrypt plaintext with a fresh 256-bit DEK wrapped by provider. Returns (key_id, payload)."""
    dek = secrets.token_bytes(32)
    nonce = secrets.token_bytes(12)
    ct = AESGCM(dek).encrypt(nonce, plaintext.encode("utf-8"), aad.encode("utf-8"))
    key_id, wrapped_dek = provider.wrap_dek(dek)
    parts = [
        "v1",
        base64.urlsafe_b64encode(key_id.encode("utf-8")).decode("ascii"),
        base64.urlsafe_b64encode(wrapped_dek).decode("ascii"),
        base64.urlsafe_b64encode(nonce).decode("ascii"),
        base64.urlsafe_b64encode(ct).decode("ascii"),
    ]
    return key_id, ":".join(parts)


def parse_envelope_key_id(payload: str) -> str | None:
    """Extract key_id from an envelope-encrypted payload without decrypting."""
    if not payload.startswith(_ENVELOPE_PREFIX):
        return None
    parts = payload.split(":")
    if len(parts) != 5:
        return None
    try:
        return base64.urlsafe_b64decode(parts[1].encode("ascii")).decode("utf-8")
    except Exception:
        return None


def decrypt_envelope(
    payload: str,
    provider: KeyProvider,
    *,
    aad: str = "",
    legacy_fernets: Iterable[Fernet] = (),
) -> str:
    """Decrypt an envelope payload, with optional legacy Fernet fallback."""
    if payload.startswith(_ENVELOPE_PREFIX):
        parts = payload.split(":")
        if len(parts) != 5:
            raise KeyDecryptionError("Malformed envelope ciphertext")
        try:
            key_id = base64.urlsafe_b64decode(parts[1].encode("ascii")).decode("utf-8")
            wrapped_dek = base64.urlsafe_b64decode(parts[2].encode("ascii"))
            nonce = base64.urlsafe_b64decode(parts[3].encode("ascii"))
            ct = base64.urlsafe_b64decode(parts[4].encode("ascii"))
        except Exception as exc:
            raise KeyDecryptionError("Invalid base64 in envelope ciphertext") from exc
        dek = provider.unwrap_dek(key_id, wrapped_dek)
        try:
            return AESGCM(dek).decrypt(nonce, ct, aad.encode("utf-8")).decode("utf-8")
        except Exception as exc:
            raise KeyDecryptionError("Envelope payload authentication failed") from exc

    # Legacy Fernet fallback
    for fernet in legacy_fernets:
        try:
            return fernet.decrypt(payload.encode("ascii")).decode("utf-8")
        except FernetInvalidToken:
            continue
    raise KeyDecryptionError("Unable to decrypt secret with envelope or legacy Fernet keys")


def rewrap_envelope(
    payload: str,
    provider: KeyProvider,
    *,
    aad: str = "",
    legacy_fernets: Iterable[Fernet] = (),
) -> tuple[str, str, bool]:
    """Re-wrap an existing envelope (or upgrade legacy Fernet) to provider.current_key_id.

    Returns (new_key_id, new_payload, changed). Idempotent when already on current_key_id.
    """
    existing_kid = parse_envelope_key_id(payload)
    if existing_kid == provider.current_key_id:
        return existing_kid, payload, False

    if payload.startswith(_ENVELOPE_PREFIX):
        parts = payload.split(":")
        if len(parts) != 5:
            raise KeyDecryptionError("Malformed envelope ciphertext")
        key_id = base64.urlsafe_b64decode(parts[1].encode("ascii")).decode("utf-8")
        wrapped_dek = base64.urlsafe_b64decode(parts[2].encode("ascii"))
        dek = provider.unwrap_dek(key_id, wrapped_dek)
        new_kid, new_wrapped = provider.wrap_dek(dek)
        new_parts = [
            "v1",
            base64.urlsafe_b64encode(new_kid.encode("utf-8")).decode("ascii"),
            base64.urlsafe_b64encode(new_wrapped).decode("ascii"),
            parts[3],
            parts[4],
        ]
        return new_kid, ":".join(new_parts), True

    # Upgrade legacy Fernet ciphertext to envelope
    plaintext = decrypt_envelope(payload, provider, aad=aad, legacy_fernets=legacy_fernets)
    new_kid, new_payload = encrypt_envelope(plaintext, provider, aad=aad)
    return new_kid, new_payload, True


@dataclass
class RotationReport:
    """Summary of an online key rotation run."""

    target_key_id: str
    credentials_rotated: int
    project_secrets_rotated: int
    skipped_already_current: int


async def rotate_keys_in_db(
    session: AsyncSession,
    provider: KeyProvider,
    *,
    legacy_fernets: Iterable[Fernet] = (),
    commit_per_row: bool = True,
) -> RotationReport:
    """Online, idempotent, resumable key rotation across all encrypted DB columns."""
    target_kid = provider.current_key_id
    # Ensure KeyRecord exists
    existing_rec = await session.get(KeyRecord, target_kid)
    if existing_rec is None:
        session.add(
            KeyRecord(
                key_id=target_kid,
                provider=provider.__class__.__name__,
                status="active",
                created_at=utcnow(),
            )
        )
        await session.commit()

    cred_rotated = 0
    sec_rotated = 0
    skipped = 0

    creds = (await session.execute(select(ProviderCredential))).scalars().all()
    for cred in creds:
        if not cred.encrypted_key:
            continue
        new_kid, new_payload, changed = rewrap_envelope(
            cred.encrypted_key,
            provider,
            legacy_fernets=legacy_fernets,
        )
        if changed:
            cred.encrypted_key = new_payload
            cred.key_id = new_kid
            cred.updated_at = utcnow()
            session.add(cred)
            cred_rotated += 1
            if commit_per_row:
                await session.commit()
        else:
            skipped += 1

    secrets_rows = (await session.execute(select(ProjectSecret))).scalars().all()
    for sec in secrets_rows:
        if not sec.encrypted_value:
            continue
        new_kid, new_payload, changed = rewrap_envelope(
            sec.encrypted_value,
            provider,
            aad=f"project:{sec.project_id}:{sec.name}",
            legacy_fernets=legacy_fernets,
        )
        if changed:
            sec.encrypted_value = new_payload
            sec.key_id = new_kid
            sec.updated_at = utcnow()
            session.add(sec)
            sec_rotated += 1
            if commit_per_row:
                await session.commit()
        else:
            skipped += 1

    if not commit_per_row:
        await session.commit()

    return RotationReport(
        target_key_id=target_kid,
        credentials_rotated=cred_rotated,
        project_secrets_rotated=sec_rotated,
        skipped_already_current=skipped,
    )
