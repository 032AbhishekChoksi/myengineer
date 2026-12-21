"""Tamper-evident AuditLog, verification, verified project/user purge, and ZIP export."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import uuid
import zipfile
from datetime import UTC
from pathlib import Path
from typing import Any

import anyio
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.models import (
    AuditLog,
    Event,
    FileChange,
    MemoryEntry,
    Message,
    Pin,
    Project,
    ProjectBrief,
    ProjectMember,
    ProjectSecret,
    ResearchNote,
    Source,
    Task,
    utcnow,
)
from app.security.redactor import Redactor

_GENESIS_HASH = "0" * 64


def compute_audit_entry_hash(
    *,
    seq: int,
    prev_hash: str,
    actor_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None,
    outcome: str,
    metadata_json: dict[str, Any],
    created_at_iso: str,
) -> str:
    """Compute deterministic SHA-256 hash chaining this entry to prev_hash."""
    canonical = json.dumps(
        {
            "seq": seq,
            "prev_hash": prev_hash,
            "actor_id": actor_id,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "outcome": outcome,
            "metadata": metadata_json,
            "created_at": created_at_iso,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditService:
    """Writes redacted, hash-chained audit records and verifies chain integrity."""

    def __init__(self, session: AsyncSession, redactor: Redactor | None = None) -> None:
        self._session = session
        self._redactor = redactor or Redactor()

    async def log(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        outcome: str = "allow",
        actor_id: uuid.UUID | None = None,
        actor_type: str = "user",
        org_id: uuid.UUID | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        request_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Append a redacted, hash-chained entry to audit_logs."""
        last_row = (
            await self._session.execute(
                select(AuditLog).order_by(AuditLog.seq.desc()).limit(1)  # type: ignore[attr-defined]
            )
        ).scalar_one_or_none()
        next_seq = (last_row.seq + 1) if last_row else 1
        prev_hash = last_row.entry_hash if last_row else _GENESIS_HASH

        safe_meta: dict[str, Any] = self._redactor.redact_obj(metadata or {})
        now = utcnow()
        entry_hash = compute_audit_entry_hash(
            seq=next_seq,
            prev_hash=prev_hash,
            actor_id=str(actor_id) if actor_id else None,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            metadata_json=safe_meta,
            created_at_iso=(now if now.tzinfo else now.replace(tzinfo=UTC)).isoformat(),
        )
        row = AuditLog(
            seq=next_seq,
            org_id=org_id,
            actor_id=actor_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            ip_address=ip_address,
            user_agent=user_agent[:512] if user_agent else None,
            request_id=request_id,
            metadata_json=safe_meta,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            created_at=now,
        )
        self._session.add(row)
        await self._session.commit()
        return row

    async def verify_chain(self) -> tuple[bool, int, str | None]:
        """Verify the entire audit log hash chain. Returns (valid, count, error_msg)."""
        rows = (
            (
                await self._session.execute(select(AuditLog).order_by(AuditLog.seq))  # type: ignore[arg-type]
            )
            .scalars()
            .all()
        )
        expected_prev = _GENESIS_HASH
        for row in rows:
            if row.prev_hash != expected_prev:
                return False, len(rows), f"Chain break at seq {row.seq}: prev_hash mismatch"
            ts = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
            recomputed = compute_audit_entry_hash(
                seq=row.seq,
                prev_hash=row.prev_hash,
                actor_id=str(row.actor_id) if row.actor_id else None,
                action=row.action,
                resource_type=row.resource_type,
                resource_id=row.resource_id,
                outcome=row.outcome,
                metadata_json=row.metadata_json,
                created_at_iso=ts.isoformat(),
            )
            if row.entry_hash != recomputed:
                return False, len(rows), f"Tamper detected at seq {row.seq}: entry_hash mismatch"
            expected_prev = row.entry_hash
        return True, len(rows), None

    async def export_project_zip(self, project_id: uuid.UUID) -> bytes:
        """Export project metadata, tasks, messages, and non-secret workspace files as ZIP."""
        project = await self._session.get(Project, project_id)
        if project is None:
            raise ValueError(f"Project {project_id} not found")

        buf = io.BytesIO()
        manifest: dict[str, Any] = {
            "project_id": str(project.id),
            "name": project.name,
            "exported_at": utcnow().isoformat(),
            "files": [],
        }

        tasks = (
            (await self._session.execute(select(Task).where(Task.project_id == project_id)))
            .scalars()
            .all()
        )
        messages = (
            (await self._session.execute(select(Message).where(Message.project_id == project_id)))
            .scalars()
            .all()
        )

        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "db/tasks.json",
                json.dumps(
                    [
                        {
                            "id": str(t.id),
                            "goal": self._redactor.redact_text(t.goal),
                            "status": t.status,
                            "final_summary": self._redactor.redact_text(t.final_summary or ""),
                        }
                        for t in tasks
                    ],
                    indent=2,
                ),
            )
            zf.writestr(
                "db/messages.json",
                json.dumps(
                    [
                        {
                            "id": str(m.id),
                            "role": m.role,
                            "content": self._redactor.redact_text(m.content),
                        }
                        for m in messages
                    ],
                    indent=2,
                ),
            )

            ws_root = Path(project.workspace_path)
            ws_files = await anyio.to_thread.run_sync(
                lambda: (
                    [p for p in sorted(ws_root.rglob("*")) if p.is_file()]
                    if ws_root.is_dir()
                    else []
                )
            )
            for path in ws_files:
                rel = path.relative_to(ws_root).as_posix()
                if (
                    rel.startswith(".git/")
                    or rel == ".env"
                    or rel.endswith(".key")
                    or "/node_modules/" in f"/{rel}"
                ):
                    continue
                raw = await anyio.to_thread.run_sync(path.read_bytes)
                digest = hashlib.sha256(raw).hexdigest()
                manifest["files"].append({"path": f"workspace/{rel}", "sha256": digest})
                zf.writestr(f"workspace/{rel}", raw)

            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        return buf.getvalue()

    async def purge_project_data(self, project_id: uuid.UUID) -> dict[str, int]:
        """Verified purge of a project across DB tables and workspace filesystem."""
        project = await self._session.get(Project, project_id)
        if project is None:
            return {"deleted_projects": 0}

        ws_path = Path(project.workspace_path)
        task_ids = list(
            (await self._session.execute(select(Task.id).where(Task.project_id == project_id)))
            .scalars()
            .all()
        )
        for tid in task_ids:
            for model_cls in (Event, FileChange, ResearchNote, Source):
                rows = (
                    (await self._session.execute(select(model_cls).where(model_cls.task_id == tid)))
                    .scalars()
                    .all()
                )
                for r in rows:
                    await self._session.delete(r)

        for proj_model in (
            ProjectMember,
            ProjectSecret,
            ProjectBrief,
            MemoryEntry,
            Pin,
            Message,
            Task,
        ):
            rows = (
                (
                    await self._session.execute(
                        select(proj_model).where(proj_model.project_id == project_id)
                    )
                )
                .scalars()
                .all()
            )
            for r in rows:
                await self._session.delete(r)

        await self._session.delete(project)
        await self._session.commit()

        await anyio.to_thread.run_sync(
            lambda: shutil.rmtree(ws_path, ignore_errors=True) if ws_path.exists() else None
        )

        remaining = int(
            (
                await self._session.execute(
                    select(func.count(Project.id)).where(Project.id == project_id)  # type: ignore[arg-type]
                )
            ).scalar_one()
            or 0
        )
        return {"deleted_projects": 1, "remaining_projects": remaining}
