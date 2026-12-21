"""Project management service with safe workspace lifecycle."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.config import Settings
from app.db.models import Project, ProjectMember, utcnow
from app.errors import ConflictError, NotFoundError, PathTraversalError
from app.schemas.project import ProjectCreate, ProjectResponse, ProjectUpdate


def _to_response(project: Project) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        name=project.name,
        description=project.description,
        workspace_path=project.workspace_path,
        settings_json=project.settings_json,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


class ProjectService:
    """Service for CRUD operations on projects and their workspace directories."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    def _safe_workspace_path(self, target: Path) -> Path:
        """Ensure target resolves strictly inside the configured workspaces root."""
        root = self._settings.workspaces_dir.resolve()
        root.mkdir(parents=True, exist_ok=True)
        resolved = target.resolve()
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise PathTraversalError(
                "Workspace path escapes configured workspaces directory"
            ) from exc
        if resolved == root:
            raise PathTraversalError("Workspace path cannot be the workspaces root itself")
        return resolved

    async def create_project(
        self,
        payload: ProjectCreate,
        *,
        org_id: uuid.UUID | None = None,
        owner_user_id: uuid.UUID | None = None,
    ) -> ProjectResponse:
        """Create a new project record and its isolated workspace directory."""
        existing = await self._session.execute(select(Project).where(Project.name == payload.name))
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(f"Project with name '{payload.name}' already exists")

        project_id = uuid.uuid4()
        workspace_dir = self._safe_workspace_path(self._settings.workspaces_dir / str(project_id))
        workspace_dir.mkdir(parents=True, exist_ok=True)

        now = utcnow()
        project = Project(
            id=project_id,
            name=payload.name,
            description=payload.description,
            workspace_path=str(workspace_dir),
            org_id=org_id,
            settings_json=payload.settings_json,
            created_at=now,
            updated_at=now,
        )
        self._session.add(project)
        if owner_user_id is not None:
            self._session.add(
                ProjectMember(
                    project_id=project_id,
                    user_id=owner_user_id,
                    role="owner",
                    created_at=now,
                )
            )
        try:
            await self._session.commit()
            await self._session.refresh(project)
        except Exception:
            await self._session.rollback()
            if workspace_dir.exists():
                shutil.rmtree(workspace_dir, ignore_errors=True)
            raise

        return _to_response(project)

    async def list_projects(self, *, org_id: uuid.UUID | None = None) -> list[ProjectResponse]:
        """List all projects ordered by creation time descending, optionally scoped to org_id."""
        stmt = select(Project)
        if org_id is not None:
            stmt = stmt.where(Project.org_id == org_id)
        stmt = stmt.order_by(Project.created_at.desc())  # type: ignore[attr-defined]
        result = await self._session.execute(stmt)
        projects = result.scalars().all()
        return [_to_response(p) for p in projects]

    async def get_project(self, project_id: uuid.UUID) -> ProjectResponse:
        """Fetch a single project by ID."""
        project = await self._session.get(Project, project_id)
        if project is None:
            raise NotFoundError(f"Project '{project_id}' not found")
        return _to_response(project)

    async def update_project(
        self, project_id: uuid.UUID, payload: ProjectUpdate
    ) -> ProjectResponse:
        """Update mutable project fields."""
        project = await self._session.get(Project, project_id)
        if project is None:
            raise NotFoundError(f"Project '{project_id}' not found")

        if payload.name is not None and payload.name != project.name:
            dup = await self._session.execute(select(Project).where(Project.name == payload.name))
            if dup.scalar_one_or_none() is not None:
                raise ConflictError(f"Project with name '{payload.name}' already exists")
            project.name = payload.name

        if payload.description is not None:
            project.description = payload.description
        if payload.settings_json is not None:
            project.settings_json = payload.settings_json

        project.updated_at = utcnow()
        self._session.add(project)
        await self._session.commit()
        await self._session.refresh(project)
        return _to_response(project)

    async def delete_project(self, project_id: uuid.UUID) -> None:
        """Delete a project and safely remove its workspace directory."""
        project = await self._session.get(Project, project_id)
        if project is None:
            raise NotFoundError(f"Project '{project_id}' not found")

        workspace_dir = self._safe_workspace_path(Path(project.workspace_path))
        await self._session.delete(project)
        await self._session.commit()

        if workspace_dir.exists():
            shutil.rmtree(workspace_dir)
