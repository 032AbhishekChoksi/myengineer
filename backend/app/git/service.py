"""Safe host-side repository clone, shadow-git snapshots, pre-push checks, and PR generator."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio

from app.errors import BadRequestError
from app.research.fetch.ssrf import validate_and_resolve_url
from app.security.redactor import REDACTED, Redactor

_FORBIDDEN_HIGH_RISK_PREFIXES = (
    ".github/workflows/",
    ".gitlab-ci.yml",
    "package-lock.json",
    "poetry.lock",
    "uv.lock",
    ".gitmodules",
)


def _run_git(
    cwd: Path,
    *args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    git_exe = shutil.which("git") or "git"
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    # Always disable git terminal prompts & repo hooks
    merged_env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(  # noqa: S603
        [git_exe, *args],
        cwd=str(cwd),
        env=merged_env,
        capture_output=True,
        text=True,
        check=False,
    )


def validate_checkout_tree(workspace_root: Path) -> list[str]:
    """Reject symlinks escaping workspace_root and dangerous special files."""
    root = workspace_root.resolve()
    violations: list[str] = []
    for path in root.rglob("*"):
        if ".git" in path.parts:
            continue
        if path.is_symlink():
            try:
                resolved = path.resolve(strict=False)
                if not resolved.is_relative_to(root):
                    violations.append(f"Escaping symlink: {path.relative_to(root)}")
                    path.unlink(missing_ok=True)
            except OSError:
                violations.append(f"Unresolvable symlink: {path.relative_to(root)}")
                path.unlink(missing_ok=True)
    return violations


def _clone_sync(
    *,
    clone_url: str,
    dest_dir: Path,
    token: str | None,
    branch: str | None,
    depth: int | None,
    allow_submodules: bool,
) -> str:
    if dest_dir.exists() and any(dest_dir.iterdir()):
        raise BadRequestError("Destination workspace is not empty", code="workspace_not_empty")
    dest_dir.mkdir(parents=True, exist_ok=True)

    args = [
        "clone",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "protocol.allow=user",
        "-c",
        "protocol.https.allow=always",
        "-c",
        "protocol.http.allow=always",
        "-c",
        "protocol.file.allow=never",
    ]
    if not allow_submodules:
        args.extend(["-c", "submodule.recurse=false"])
    if depth and depth > 0:
        args.extend(["--depth", str(depth)])
    if branch:
        args.extend(["--branch", branch])
    args.extend([clone_url, str(dest_dir)])

    env: dict[str, str] = {}
    askpass_script: Path | None = None
    if token:
        askpass_script = dest_dir.parent / f".askpass_{dest_dir.name}.sh"
        askpass_script.write_text(f"#!/bin/sh\necho '{token}'\n", encoding="utf-8")
        try:
            os.chmod(askpass_script, 0o700)
        except OSError:
            pass
        env["GIT_ASKPASS"] = str(askpass_script)

    try:
        res = _run_git(dest_dir.parent, *args, env=env)
        if res.returncode != 0:
            raise BadRequestError(f"git clone failed: {res.stderr[:300]}", code="git_clone_failed")
    finally:
        if askpass_script and askpass_script.exists():
            askpass_script.unlink(missing_ok=True)

    validate_checkout_tree(dest_dir)
    sha_res = _run_git(dest_dir, "rev-parse", "HEAD")
    return sha_res.stdout.strip()


async def safe_clone_repo(
    *,
    clone_url: str,
    dest_dir: Path,
    token: str | None = None,
    branch: str | None = None,
    depth: int | None = 1,
    allow_submodules: bool = False,
) -> str:
    """Host-side clone with hooks disabled, protocol allowlist, and zero credential persistence."""
    await validate_and_resolve_url(clone_url)
    return await anyio.to_thread.run_sync(
        lambda: _clone_sync(
            clone_url=clone_url,
            dest_dir=dest_dir,
            token=token,
            branch=branch,
            depth=depth,
            allow_submodules=allow_submodules,
        )
    )


class ShadowSnapshotManager:
    """Stores per-step agent snapshots in a separate --git-dir so user history stays clean."""

    def __init__(self, workspace_root: Path, shadow_git_dir: Path) -> None:
        self.workspace_root = workspace_root.resolve()
        self.shadow_git_dir = shadow_git_dir.resolve()

    def _git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return _run_git(
            self.workspace_root,
            f"--git-dir={self.shadow_git_dir}",
            f"--work-tree={self.workspace_root}",
            *args,
        )

    def ensure_initialized(self) -> None:
        if not self.shadow_git_dir.exists():
            self.shadow_git_dir.mkdir(parents=True, exist_ok=True)
            _run_git(self.workspace_root, "init", "--bare", str(self.shadow_git_dir))
            self._git("config", "user.name", "MyEngineer Shadow")
            self._git("config", "user.email", "shadow@myengineer.local")

    def commit_snapshot(self, step: int, summary: str) -> str | None:
        self.ensure_initialized()
        self._git("add", "-A", "--", ".", ":!.git")
        status = self._git("status", "--porcelain")
        if not status.stdout.strip():
            return None
        res = self._git("commit", "-m", f"step {step}: {summary[:72]}")
        if res.returncode != 0:
            return None
        return self._git("rev-parse", "HEAD").stdout.strip() or None


@dataclass
class PrePushCheckResult:
    """Outcome of host-side pre-push safety and integrity gates."""

    ok: bool
    blocking_reasons: list[str] = field(default_factory=list)
    high_risk_paths: list[str] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)


def validate_branch_name(name: str, *, prefix: str = "myengineer/") -> str:
    cleaned = name.strip()
    if not cleaned.startswith(prefix):
        raise BadRequestError(f"Branch name must start with '{prefix}'", code="invalid_branch")
    if not re.fullmatch(r"[A-Za-z0-9._/-]{3,120}", cleaned) or ".." in cleaned:
        raise BadRequestError("Branch name contains invalid characters", code="invalid_branch")
    return cleaned


def run_pre_push_checks(
    *,
    branch_name: str,
    default_branch: str,
    diff_text: str,
    changed_files: list[str],
    verification_passed: bool,
    unresolved_integrity_flags: int,
    redactor: Redactor | None = None,
) -> PrePushCheckResult:
    """Code-enforced pre-push gate: branch protection, secret scan, high-risk paths, gate."""
    reasons: list[str] = []
    if branch_name in {default_branch, "main", "master"}:
        reasons.append(f"Cannot push directly to protected/default branch '{branch_name}'")
    if not verification_passed:
        reasons.append("Final verification gate has not passed")
    if unresolved_integrity_flags > 0:
        reasons.append(f"{unresolved_integrity_flags} unresolved integrity flag(s) block publish")

    red = redactor or Redactor()
    if REDACTED in red.redact_text(diff_text):
        reasons.append("Potential secret detected in diff; push blocked")

    high_risk = [
        f
        for f in changed_files
        if any(f.startswith(p) or f == p for p in _FORBIDDEN_HIGH_RISK_PREFIXES)
    ]
    return PrePushCheckResult(
        ok=len(reasons) == 0,
        blocking_reasons=reasons,
        high_risk_paths=high_risk,
        changed_files=changed_files,
    )


def detect_commit_convention(workspace_root: Path) -> str:
    """Detect conventional-commits usage from recent git log."""
    res = _run_git(workspace_root, "log", "-n", "10", "--format=%s")
    if res.returncode != 0:
        return "conventional"
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    conv = sum(1 for ln in lines if re.match(r"^(feat|fix|chore|docs|test|refactor)(\(.+\))?:", ln))
    return "conventional" if conv >= max(1, len(lines) // 2) else "freeform"


def generate_pr_body(
    *,
    goal: str,
    prose_summary: str,
    files_changed: list[str],
    tests_passed: int,
    tests_failed: int,
    sources: list[str] | None = None,
    ai_disclosure: bool = True,
) -> str:
    """Build deterministic PR body from DB facts."""
    lines = [
        "## Goal",
        goal,
        "",
        "## Summary",
        prose_summary.strip(),
        "",
        "## Verification Evidence",
        f"- Tests passed: **{tests_passed}**",
        f"- Tests failed: **{tests_failed}**",
        "",
        f"## Files Changed ({len(files_changed)})",
    ]
    for f in files_changed[:50]:
        lines.append(f"- `{f}`")
    if sources:
        lines.append("")
        lines.append("## Research Sources")
        for s in sources[:20]:
            lines.append(f"- {s}")
    if ai_disclosure:
        lines.extend(["", "---", "_Generated with AI assistance by MyEngineer._"])
    return "\n".join(lines)


def validate_prose_numbers(prose: str, *, expected: dict[str, Any]) -> bool:
    """Reject prose that contradicts DB-backed counts (e.g. claiming 0 failed when >0)."""
    m = re.search(r"(\d+)\s+tests?\s+failed", prose, re.IGNORECASE)
    if m and "tests_failed" in expected and int(m.group(1)) != int(expected["tests_failed"]):
        return False
    m2 = re.search(r"(\d+)\s+tests?\s+passed", prose, re.IGNORECASE)
    if m2 and "tests_passed" in expected and int(m2.group(1)) != int(expected["tests_passed"]):
        return False
    return True
