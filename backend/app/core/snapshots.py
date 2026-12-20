"""Git-based workspace snapshots for step commits, diffs, and rollback."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import anyio

_DEFAULT_GITIGNORE = """# MyEngineer workspace defaults
.venv/
venv/
__pycache__/
*.pyc
node_modules/
.DS_Store
.env
"""


def _run_git(workspace_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    git_exe = shutil.which("git") or "git"
    return subprocess.run(  # noqa: S603
        [git_exe, *args],
        cwd=str(workspace_root),
        capture_output=True,
        text=True,
        check=False,
    )


def ensure_git_repo_sync(workspace_root: Path) -> None:
    """Initialize a local git repo in workspace_root if one does not exist yet."""
    workspace_root.mkdir(parents=True, exist_ok=True)
    git_dir = workspace_root / ".git"
    if not git_dir.exists():
        _run_git(workspace_root, "init")
        _run_git(workspace_root, "config", "user.name", "MyEngineer Agent")
        _run_git(workspace_root, "config", "user.email", "agent@myengineer.local")
        gitignore = workspace_root / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text(_DEFAULT_GITIGNORE, encoding="utf-8")
        _run_git(workspace_root, "add", "-A")
        _run_git(
            workspace_root, "commit", "-m", "chore: initial workspace snapshot", "--allow-empty"
        )


def commit_step_snapshot_sync(workspace_root: Path, step: int, summary: str) -> str | None:
    """Commit any changed files in workspace_root and return the new commit SHA."""
    ensure_git_repo_sync(workspace_root)
    status = _run_git(workspace_root, "status", "--porcelain")
    if not status.stdout.strip():
        return None
    _run_git(workspace_root, "add", "-A")
    msg = f"step {step}: {summary[:72]}"
    res = _run_git(workspace_root, "commit", "-m", msg)
    if res.returncode != 0:
        return None
    sha_res = _run_git(workspace_root, "rev-parse", "HEAD")
    return sha_res.stdout.strip() or None


def rollback_to_step_sync(workspace_root: Path, target_step: int) -> str:
    """Reset workspace to the commit matching `step {target_step}:` (or initial commit for 0)."""
    ensure_git_repo_sync(workspace_root)
    log_res = _run_git(workspace_root, "log", "--format=%H %s", "-n", "200")
    if log_res.returncode != 0:
        raise RuntimeError(f"Failed to read git log: {log_res.stderr}")

    target_sha: str | None = None
    lines = [ln.strip() for ln in log_res.stdout.splitlines() if ln.strip()]
    if target_step == 0 and lines:
        target_sha = lines[-1].split(" ", 1)[0]
    else:
        prefix = f"step {target_step}:"
        for ln in lines:
            sha, subject = ln.split(" ", 1)
            if subject.startswith(prefix):
                target_sha = sha
                break

    if not target_sha:
        raise ValueError(f"No snapshot commit found for step {target_step}")

    reset_res = _run_git(workspace_root, "reset", "--hard", target_sha)
    if reset_res.returncode != 0:
        raise RuntimeError(f"git reset failed: {reset_res.stderr}")
    _run_git(workspace_root, "clean", "-fd")
    return target_sha


async def ensure_git_repo(workspace_root: Path) -> None:
    """Async wrapper around ensure_git_repo_sync."""
    await anyio.to_thread.run_sync(ensure_git_repo_sync, workspace_root)


async def commit_step_snapshot(workspace_root: Path, step: int, summary: str) -> str | None:
    """Async wrapper around commit_step_snapshot_sync."""
    return await anyio.to_thread.run_sync(commit_step_snapshot_sync, workspace_root, step, summary)


async def rollback_to_step(workspace_root: Path, target_step: int) -> str:
    """Async wrapper around rollback_to_step_sync."""
    return await anyio.to_thread.run_sync(rollback_to_step_sync, workspace_root, target_step)
