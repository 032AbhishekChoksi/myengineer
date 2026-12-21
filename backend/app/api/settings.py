"""Settings endpoints for provider credentials and model-role mappings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.authz.deps import require_permission
from app.authz.policy import Principal
from app.deps import get_credential_service, get_llm_gateway
from app.llm.gateway import LLMGateway
from app.schemas.llm import (
    ModelRolesPayload,
    ProviderConfigUpdate,
    ProviderStatusResponse,
    ProviderTestResponse,
)
from app.services.credential_service import CredentialService

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/providers", response_model=list[ProviderStatusResponse])
async def list_providers(
    _principal: Principal = Depends(require_permission("settings.read")),
    service: CredentialService = Depends(get_credential_service),
) -> list[ProviderStatusResponse]:
    """List all providers and their configuration status without exposing keys."""
    statuses = await service.list_provider_statuses()
    return [ProviderStatusResponse(**item) for item in statuses]


@router.get("/providers/{provider}", response_model=ProviderStatusResponse)
async def get_provider(
    provider: str,
    _principal: Principal = Depends(require_permission("settings.read")),
    service: CredentialService = Depends(get_credential_service),
) -> ProviderStatusResponse:
    """Get configuration status for a single provider."""
    data = await service.get_provider_status(provider)
    return ProviderStatusResponse(**data)


@router.put("/providers/{provider}", response_model=ProviderStatusResponse)
async def update_provider(
    provider: str,
    payload: ProviderConfigUpdate,
    _principal: Principal = Depends(require_permission("settings.write")),
    service: CredentialService = Depends(get_credential_service),
) -> ProviderStatusResponse:
    """Encrypt and store a provider's API key and optional base URL."""
    data = await service.set_provider_credential(
        provider,
        api_key=payload.api_key,
        base_url=payload.base_url,
    )
    return ProviderStatusResponse(**data)


@router.delete("/providers/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(
    provider: str,
    _principal: Principal = Depends(require_permission("settings.write")),
    service: CredentialService = Depends(get_credential_service),
) -> None:
    """Delete stored credentials for a provider."""
    await service.delete_provider_credential(provider)


@router.post("/providers/{provider}/test", response_model=ProviderTestResponse)
async def test_provider(
    provider: str,
    _principal: Principal = Depends(require_permission("settings.write")),
    gateway: LLMGateway = Depends(get_llm_gateway),
) -> ProviderTestResponse:
    """Run a health check against a provider using its configured credentials."""
    try:
        adapter = await gateway.build_provider(provider)
        ok = await adapter.health_check()
        return ProviderTestResponse(
            provider=provider,
            ok=ok,
            error=None if ok else "Health check returned false",
        )
    except Exception as exc:
        return ProviderTestResponse(provider=provider, ok=False, error=str(exc))


@router.get("/model-roles", response_model=ModelRolesPayload)
async def get_model_roles(
    _principal: Principal = Depends(require_permission("settings.read")),
    service: CredentialService = Depends(get_credential_service),
) -> ModelRolesPayload:
    """Return effective model-role mappings."""
    roles = await service.get_model_roles()
    return ModelRolesPayload.model_validate({"roles": roles})


@router.put("/model-roles", response_model=ModelRolesPayload)
async def update_model_roles(
    payload: ModelRolesPayload,
    _principal: Principal = Depends(require_permission("settings.write")),
    service: CredentialService = Depends(get_credential_service),
) -> ModelRolesPayload:
    """Persist model-role overrides."""
    raw_roles = {k: v.model_dump() for k, v in payload.roles.items()}
    updated = await service.update_model_roles(raw_roles)
    return ModelRolesPayload.model_validate({"roles": updated})
