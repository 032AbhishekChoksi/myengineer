"""Model catalog loader and provider/role resolution registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.errors import BadRequestError
from app.llm.types import ModelInfo, ProviderCatalogInfo

_DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "models.yaml"


class ModelRegistry:
    """Loads models.yaml and resolves provider/model identifiers and role defaults."""

    def __init__(self, catalog_path: Path | None = None) -> None:
        path = catalog_path or _DEFAULT_CATALOG_PATH
        raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

        self._providers: dict[str, ProviderCatalogInfo] = {}
        for name, cfg in (raw.get("providers") or {}).items():
            self._providers[name] = ProviderCatalogInfo(
                name=name,
                display_name=str(cfg.get("display_name", name)),
                type=str(cfg.get("type", name)),
                base_url=cfg.get("base_url"),
                requires_api_key=bool(cfg.get("requires_api_key", True)),
            )

        self._models: dict[str, ModelInfo] = {}
        for entry in raw.get("models") or []:
            info = ModelInfo(
                id=str(entry["id"]),
                provider=str(entry["provider"]),
                model_name=str(entry["model_name"]),
                display_name=str(entry.get("display_name", entry["model_name"])),
                context_window=int(entry.get("context_window", 32768)),
                input_cost_per_1m=float(entry.get("input_cost_per_1m", 0.0)),
                output_cost_per_1m=float(entry.get("output_cost_per_1m", 0.0)),
                supports_json_schema=bool(entry.get("supports_json_schema", False)),
                supports_tools=bool(entry.get("supports_tools", True)),
            )
            self._models[info.id] = info

        self._roles: dict[str, dict[str, Any]] = dict(raw.get("roles") or {})

    def list_providers(self) -> list[ProviderCatalogInfo]:
        """Return all configured providers from the catalog."""
        return list(self._providers.values())

    def get_provider_info(self, provider: str) -> ProviderCatalogInfo | None:
        """Return catalog metadata for a provider if known."""
        return self._providers.get(provider)

    def list_models(self) -> list[ModelInfo]:
        """Return all models in the catalog."""
        return [m.model_copy() for m in self._models.values()]

    def get_model_info(self, model_id: str) -> ModelInfo | None:
        """Look up model metadata by full 'provider/model' ID."""
        return self._models.get(model_id)

    def resolve_model(self, model_ref: str) -> tuple[str, str, ModelInfo | None]:
        """Split 'provider/model-name' into (provider, model_name, catalog_info)."""
        cleaned = model_ref.strip()
        if "/" not in cleaned:
            raise BadRequestError(
                f"Model '{model_ref}' must be formatted as 'provider/model-name'",
                code="invalid_model",
            )
        provider, model_name = cleaned.split("/", 1)
        if not provider or not model_name:
            raise BadRequestError(
                f"Model '{model_ref}' must be formatted as 'provider/model-name'",
                code="invalid_model",
            )
        if provider not in self._providers:
            raise BadRequestError(
                f"Unknown LLM provider '{provider}'",
                code="unknown_provider",
            )
        return provider, model_name, self._models.get(cleaned)

    def get_role_candidates(
        self,
        role: str,
        overrides: dict[str, dict[str, Any]] | None = None,
    ) -> list[str]:
        """Return ordered [primary, *fallbacks] model IDs for a role."""
        override_cfg = (overrides or {}).get(role)
        base_cfg = self._roles.get(role)
        if override_cfg is None and base_cfg is None:
            raise BadRequestError(f"Unknown model role '{role}'", code="unknown_role")

        cfg = override_cfg or base_cfg or {}
        primary = cfg.get("default")
        fallbacks = cfg.get("fallbacks") or []
        candidates: list[str] = []
        if primary:
            candidates.append(str(primary))
        for fb in fallbacks:
            fb_str = str(fb)
            if fb_str not in candidates:
                candidates.append(fb_str)
        if not candidates:
            raise BadRequestError(f"No models configured for role '{role}'", code="empty_role")
        return candidates

    def default_roles(self) -> dict[str, dict[str, Any]]:
        """Return a copy of the default role mappings from models.yaml."""
        return {
            role: {
                "default": cfg.get("default"),
                "fallbacks": list(cfg.get("fallbacks") or []),
            }
            for role, cfg in self._roles.items()
        }
