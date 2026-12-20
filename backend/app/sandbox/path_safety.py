"""Host-side workspace path safety enforcement."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from app.errors import PathTraversalError


def normalize_workspace_relpath(raw_path: str) -> str:
    """Normalize a user/model-supplied path into a workspace-relative POSIX path.

    Accepts relative paths (e.g. 'src/main.py') or '/workspace/...' container paths.
    Rejects empty paths, null bytes, Windows drive letters, or absolute paths outside '/workspace'.
    """
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned or "\x00" in cleaned:
        raise PathTraversalError("Path cannot be empty or contain null bytes")

    # Reject Windows drive letters (e.g. C:/...)
    if len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha():
        raise PathTraversalError(f"Absolute host paths are not allowed: {raw_path}")

    if cleaned == "/workspace" or cleaned == "/workspace/":
        return "."
    if cleaned.startswith("/workspace/"):
        cleaned = cleaned[len("/workspace/") :]
    elif cleaned.startswith("/"):
        raise PathTraversalError(f"Path outside /workspace is not allowed: {raw_path}")

    posix = PurePosixPath(cleaned)
    parts: list[str] = []
    for part in posix.parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise PathTraversalError(f"Path traversal outside workspace: {raw_path}")
            parts.pop()
        else:
            parts.append(part)

    return "/".join(parts) if parts else "."


def resolve_workspace_path(workspace_root: Path, raw_path: str) -> Path:
    """Resolve raw_path strictly inside workspace_root, rejecting traversal and symlink escapes."""
    root = workspace_root.resolve()
    rel = normalize_workspace_relpath(raw_path)
    candidate = root if rel == "." else root / rel

    # Walk each component from root to candidate to reject any symlink pointing outside root
    cur = root
    if rel != ".":
        for part in PurePosixPath(rel).parts:
            cur = cur / part
            if cur.is_symlink():
                target = cur.resolve()
                try:
                    target.relative_to(root)
                except ValueError as exc:
                    raise PathTraversalError(
                        f"Symlink escapes workspace boundary: {raw_path}"
                    ) from exc

    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PathTraversalError(f"Resolved path escapes workspace: {raw_path}") from exc
    return resolved


def to_container_path(workspace_root: Path, raw_path: str) -> str:
    """Convert a validated workspace path to its '/workspace/...' container path."""
    resolved = resolve_workspace_path(workspace_root, raw_path)
    root = workspace_root.resolve()
    rel = resolved.relative_to(root).as_posix()
    return "/workspace" if rel == "." else f"/workspace/{rel}"
