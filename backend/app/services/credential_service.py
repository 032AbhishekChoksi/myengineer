"""Fernet-encrypted provider credential management and model-role settings."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.config import Settings
from app.db.models import AppSetting, ProviderCredential, utcnow
from app.errors import BadRequestError
from app.llm.registry import ModelRegistry
from app.security.keys import (
    KeyDecryptionError,
    KeyProvider,
    LocalKeyProvider,
    decrypt_envelope,
    encrypt_envelope,
)


@dataclass(frozen=True)
class ResolvedCredential:
    """Decrypted provider credential resolved from DB or environment fallback."""

    provider: str
    api_key: str | None
    base_url: str | None
    source: str  # "db" | "env" | "none"


def mask_api_key(api_key: str) -> str:
    """Return a masked representation showing only the last 4 characters."""
    if len(api_key) <= 4:
        return "****"
    return f"****{api_key[-4:]}"


class CredentialService:
    """Manages Fernet-encrypted API keys and provider configuration."""

    _ROLES_SETTING_KEY = "model_roles"

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        registry: ModelRegistry,
        key_provider: KeyProvider | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._registry = registry
        self._fernet = self._init_fernet()
        self._key_provider = key_provider or LocalKeyProvider.from_settings(settings)

    def _init_fernet(self) -> Fernet:
        if self._settings.fernet_secret_key is not None:
            raw = self._settings.fernet_secret_key.get_secret_value().encode("utf-8")
            return Fernet(raw)

        key_file = self._settings.secret_key_file
        if key_file.exists():
            raw = key_file.read_bytes().strip()
            return Fernet(raw)

        key_file.parent.mkdir(parents=True, exist_ok=True)
        generated = Fernet.generate_key()
        key_file.write_bytes(generated)
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return Fernet(generated)

    def _validate_provider(self, provider: str) -> None:
        if self._registry.get_provider_info(provider) is None:
            raise BadRequestError(f"Unknown provider '{provider}'", code="unknown_provider")

    def _env_key_for(self, provider: str) -> str | None:
        mapping = {
            "openai": self._settings.openai_api_key,
            "anthropic": self._settings.anthropic_api_key,
            "gemini": self._settings.gemini_api_key,
        }
        secret = mapping.get(provider)
        if secret is not None:
            val = secret.get_secret_value().strip()
            if val:
                return val
        env_var = f"{provider.upper()}_API_KEY"
        val = os.environ.get(env_var, "").strip()
        return val or None

    def _default_base_url(self, provider: str) -> str | None:
        if provider == "ollama":
            return self._settings.ollama_base_url
        info = self._registry.get_provider_info(provider)
        return info.base_url if info else None

    async def set_provider_credential(
        self,
        provider: str,
        *,
        api_key: str | None,
        base_url: str | None,
    ) -> dict[str, Any]:
        """Encrypt and store (or update) a provider's API key and base_url."""
        self._validate_provider(provider)
        result = await self._session.execute(
            select(ProviderCredential).where(ProviderCredential.provider == provider)
        )
        row = result.scalar_one_or_none()
        now = utcnow()

        if row is None:
            if not api_key:
                encrypted = ""
                key_id = None
            else:
                key_id, encrypted = encrypt_envelope(api_key, self._key_provider)
            row = ProviderCredential(
                provider=provider,
                encrypted_key=encrypted,
                key_id=key_id,
                base_url=base_url,
                created_at=now,
                updated_at=now,
            )
            self._session.add(row)
        else:
            if api_key is not None:
                if api_key:
                    key_id, encrypted = encrypt_envelope(api_key, self._key_provider)
                    row.encrypted_key = encrypted
                    row.key_id = key_id
                else:
                    row.encrypted_key = ""
                    row.key_id = None
            row.base_url = base_url
            row.updated_at = now
            self._session.add(row)

        await self._session.commit()
        return await self.get_provider_status(provider)

    async def delete_provider_credential(self, provider: str) -> None:
        """Delete stored credentials for a provider."""
        self._validate_provider(provider)
        result = await self._session.execute(
            select(ProviderCredential).where(ProviderCredential.provider == provider)
        )
        row = result.scalar_one_or_none()
        if row is not None:
            await self._session.delete(row)
            await self._session.commit()

    async def resolve_credential(self, provider: str) -> ResolvedCredential:
        """Resolve decrypted API key and base_url from DB, falling back to env."""
        self._validate_provider(provider)
        result = await self._session.execute(
            select(ProviderCredential).where(ProviderCredential.provider == provider)
        )
        row = result.scalar_one_or_none()
        default_base = self._default_base_url(provider)

        if row is not None and row.encrypted_key:
            try:
                decrypted = decrypt_envelope(
                    row.encrypted_key,
                    self._key_provider,
                    legacy_fernets=(self._fernet,),
                )
            except (InvalidToken, KeyDecryptionError) as exc:
                raise BadRequestError(
                    f"Stored credential for '{provider}' could not be decrypted",
                    code="credential_decrypt_error",
                ) from exc
            return ResolvedCredential(
                provider=provider,
                api_key=decrypted,
                base_url=row.base_url or default_base,
                source="db",
            )

        env_key = self._env_key_for(provider)
        base_url = row.base_url if (row and row.base_url) else default_base
        if env_key:
            return ResolvedCredential(
                provider=provider,
                api_key=env_key,
                base_url=base_url,
                source="env",
            )
        return ResolvedCredential(
            provider=provider,
            api_key=None,
            base_url=base_url,
            source="none",
        )

    async def get_provider_status(self, provider: str) -> dict[str, Any]:
        """Return write-safe status (configured bool + masked suffix, never raw key)."""
        info = self._registry.get_provider_info(provider)
        if info is None:
            raise BadRequestError(f"Unknown provider '{provider}'", code="unknown_provider")

        resolved = await self.resolve_credential(provider)
        configured = (not info.requires_api_key) or (resolved.api_key is not None)
        masked = mask_api_key(resolved.api_key) if resolved.api_key else None
        return {
            "provider": provider,
            "display_name": info.display_name,
            "requires_api_key": info.requires_api_key,
            "configured": configured,
            "source": resolved.source,
            "masked_key": masked,
            "base_url": resolved.base_url,
        }

    async def list_provider_statuses(self) -> list[dict[str, Any]]:
        """Return write-safe status for all catalog providers."""
        return [await self.get_provider_status(p.name) for p in self._registry.list_providers()]

    async def get_model_roles(self) -> dict[str, dict[str, Any]]:
        """Return effective model-role mappings (DB overrides merged over models.yaml)."""
        defaults = self._registry.default_roles()
        result = await self._session.execute(
            select(AppSetting).where(AppSetting.key == self._ROLES_SETTING_KEY)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return defaults
        merged = dict(defaults)
        for role, cfg in row.value_json.items():
            if role in merged and isinstance(cfg, dict):
                merged[role] = {
                    "default": cfg.get("default", merged[role].get("default")),
                    "fallbacks": list(cfg.get("fallbacks", merged[role].get("fallbacks", []))),
                }
        return merged

    async def update_model_roles(
        self, roles: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Validate and persist model-role mappings."""
        defaults = self._registry.default_roles()
        for role, cfg in roles.items():
            if role not in defaults:
                raise BadRequestError(f"Unknown model role '{role}'", code="unknown_role")
            default_model = cfg.get("default")
            if default_model:
                self._registry.resolve_model(str(default_model))
            for fb in cfg.get("fallbacks") or []:
                self._registry.resolve_model(str(fb))

        result = await self._session.execute(
            select(AppSetting).where(AppSetting.key == self._ROLES_SETTING_KEY)
        )
        row = result.scalar_one_or_none()
        now = utcnow()
        if row is None:
            row = AppSetting(
                key=self._ROLES_SETTING_KEY,
                value_json=roles,
                created_at=now,
                updated_at=now,
            )
        else:
            row.value_json = roles
            row.updated_at = now
        self._session.add(row)
        await self._session.commit()
        return await self.get_model_roles()
