"""Project CRUD endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.deps import authorize_project, require_permission
from app.authz.policy import Principal
from app.deps import get_db_session, get_project_service
from app.schemas.project import ProjectCreate, ProjectResponse, ProjectUpdate
from app.services.project_service import ProjectService

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    principal: Principal = Depends(require_permission("projects.create")),
    service: ProjectService = Depends(get_project_service),
) -> ProjectResponse:
    """Create a new project and its workspace directory."""
    return await service.create_project(
        payload,
        org_id=principal.org_id,
        owner_user_id=principal.user_id if principal.auth_method != "local" else None,
    )


@router.get("", response_model=list[ProjectResponse])
async def list_projects(
    principal: Principal = Depends(require_permission("projects.list")),
    service: ProjectService = Depends(get_project_service),
) -> list[ProjectResponse]:
    """List all projects."""
    org_filter = (
        None if (principal.auth_method == "local" or principal.is_superadmin) else principal.org_id
    )
    return await service.list_projects(org_id=org_filter)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: uuid.UUID,
    principal: Principal = Depends(require_permission("projects.read")),
    session: AsyncSession = Depends(get_db_session),
    service: ProjectService = Depends(get_project_service),
) -> ProjectResponse:
    """Get a project by ID."""
    await authorize_project(session, principal, project_id, "projects.read")
    return await service.get_project(project_id)


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    principal: Principal = Depends(require_permission("projects.update")),
    session: AsyncSession = Depends(get_db_session),
    service: ProjectService = Depends(get_project_service),
) -> ProjectResponse:
    """Update a project's metadata or settings."""
    await authorize_project(session, principal, project_id, "projects.update")
    return await service.update_project(project_id, payload)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID,
    principal: Principal = Depends(require_permission("projects.delete")),
    session: AsyncSession = Depends(get_db_session),
    service: ProjectService = Depends(get_project_service),
) -> None:
    """Delete a project and its workspace directory."""
    await authorize_project(session, principal, project_id, "projects.delete")
    await service.delete_project(project_id)
