"""Workspace file tree, read, and optimistic-ETag write endpoints."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import anyio
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.deps import authorize_project, require_permission
from app.authz.policy import Principal
from app.core.events import EventBus
from app.core.task_manager import TaskManager
from app.deps import get_db_session, get_event_bus, get_task_manager
from app.errors import BadRequestError, ConflictError, NotFoundError
from app.sandbox.path_safety import normalize_workspace_relpath, resolve_workspace_path
from app.schemas.task import FileContentResponse, FileTreeNode, FileWriteRequest

router = APIRouter(prefix="/api/projects/{project_id}/files", tags=["files"])

_SKIP_TREE = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})
_MAX_FILE_READ_BYTES = 512 * 1024  # 512 KB


def _compute_etag(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _build_tree(
    root: Path, current: Path, depth: int = 0, max_depth: int = 6
) -> list[FileTreeNode]:
    if depth >= max_depth:
        return []
    nodes: list[FileTreeNode] = []
    try:
        children = sorted(current.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError:
        return []
    for child in children:
        if child.name in _SKIP_TREE:
            continue
        rel = child.relative_to(root).as_posix()
        is_dir = child.is_dir()
        nodes.append(
            FileTreeNode(
                id=rel,
                name=child.name,
                path=rel,
                is_dir=is_dir,
                size=None if is_dir else child.stat().st_size,
                children=_build_tree(root, child, depth + 1, max_depth) if is_dir else None,
            )
        )
    return nodes


@router.get("", response_model=list[FileTreeNode])
async def get_project_file_tree(
    project_id: uuid.UUID,
    principal: Principal = Depends(require_permission("files.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[FileTreeNode]:
    """Return the workspace file tree for a project."""
    project = await authorize_project(session, principal, project_id, "files.read")

    def _read_tree() -> list[FileTreeNode]:
        root = Path(project.workspace_path).resolve()
        if not root.is_dir():
            return []
        return _build_tree(root, root)

    return await anyio.to_thread.run_sync(_read_tree)


@router.get("/content", response_model=FileContentResponse)
async def get_file_content(
    project_id: uuid.UUID,
    path: str = Query(min_length=1),
    principal: Principal = Depends(require_permission("files.read")),
    session: AsyncSession = Depends(get_db_session),
) -> FileContentResponse:
    """Read a workspace text file with size cap and ETag."""
    project = await authorize_project(session, principal, project_id, "files.read")
    rel = normalize_workspace_relpath(path)

    def _read_file() -> bytes:
        root = Path(project.workspace_path).resolve()
        target = resolve_workspace_path(root, rel)
        if not target.is_file():
            raise NotFoundError(f"File '{rel}' not found")
        return target.read_bytes()

    raw = await anyio.to_thread.run_sync(_read_file)
    if b"\x00" in raw[:8192]:
        raise BadRequestError("Cannot open binary file in text editor", code="binary_file")

    etag = _compute_etag(raw)
    truncated = len(raw) > _MAX_FILE_READ_BYTES
    clipped = raw[:_MAX_FILE_READ_BYTES] if truncated else raw
    try:
        text = clipped.decode("utf-8")
    except UnicodeDecodeError:
        text = clipped.decode("utf-8", errors="replace")

    return FileContentResponse(
        path=rel,
        content=text,
        etag=etag,
        truncated=truncated,
        size_bytes=len(raw),
    )


@router.put("/content", response_model=FileContentResponse)
async def put_file_content(
    project_id: uuid.UUID,
    payload: FileWriteRequest,
    principal: Principal = Depends(require_permission("files.write")),
    session: AsyncSession = Depends(get_db_session),
    manager: TaskManager = Depends(get_task_manager),
    event_bus: EventBus = Depends(get_event_bus),
) -> FileContentResponse:
    """Save edits to a workspace file using optimistic ETag concurrency control."""
    project = await authorize_project(session, principal, project_id, "files.write")

    if manager.is_project_running(project_id):
        raise ConflictError(
            "Cannot edit files while an agent task is running for this project",
            code="agent_task_running",
        )

    rel = normalize_workspace_relpath(payload.path)
    new_bytes = payload.content.encode("utf-8")

    def _check_and_write() -> str:
        root = Path(project.workspace_path).resolve()
        target = resolve_workspace_path(root, rel)
        if not target.is_file():
            raise NotFoundError(f"File '{rel}' not found")
        current_bytes = target.read_bytes()
        current_etag = _compute_etag(current_bytes)
        if payload.if_match_etag != current_etag:
            raise ConflictError(
                "File was modified since you opened it (ETag mismatch)",
                code="etag_conflict",
            )
        target.write_bytes(new_bytes)
        return _compute_etag(new_bytes)

    new_etag = await anyio.to_thread.run_sync(_check_and_write)

    event_bus.emit_project_event(
        project_id,
        "files_changed",
        {"path": rel, "kind": "modify"},
    )
    return FileContentResponse(
        path=rel,
        content=payload.content,
        etag=new_etag,
        truncated=False,
        size_bytes=len(new_bytes),
    )
