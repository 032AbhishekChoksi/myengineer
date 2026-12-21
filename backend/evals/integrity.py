"""Anti-contamination integrity checks and prompt lint."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

_FORBIDDEN_PROMPT_TERMS = (
    "swe-bench",
    "swebench",
    "swe_bench",
    "humaneval",
    "mbpp",
    "django__",
    "sympy__",
    "scikit-learn__",
)


@dataclass
class IntegrityReport:
    """Result of scanning workspace or prompts for benchmark contamination."""

    ok: bool
    violations: list[str] = field(default_factory=list)


def check_workspace_leakage(
    workspace_root: Path,
    *,
    gold_patch: str = "",
    hidden_test_files: list[str] | None = None,
    hidden_test_hashes: set[str] | None = None,
) -> IntegrityReport:
    """Scan agent-visible workspace for gold patch hunks or hidden test files/hashes."""
    violations: list[str] = []
    root = workspace_root.resolve()

    # 1. Check hidden test filenames
    for rel in hidden_test_files or ():
        if (root / rel).exists():
            violations.append(f"Hidden test file present in workspace: {rel}")

    # 2. Check hidden test content hashes
    if hidden_test_hashes:
        for path in root.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest in hidden_test_hashes:
                violations.append(f"Hidden test content hash matched: {path.relative_to(root)}")

    # 3. Check distinctive gold-patch added lines (>= 25 chars)
    if gold_patch.strip():
        added_lines = [
            ln[1:].strip()
            for ln in gold_patch.splitlines()
            if ln.startswith("+") and not ln.startswith("+++") and len(ln.strip()) >= 25
        ]
        if added_lines:
            for path in root.rglob("*"):
                if not path.is_file() or ".git" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for line in added_lines:
                    if line in text:
                        violations.append(
                            f"Gold patch hunk detected in {path.relative_to(root)}: {line[:40]}"
                        )
                        break

    return IntegrityReport(ok=len(violations) == 0, violations=violations)


def lint_prompts_for_contamination(prompts_dir: Path) -> IntegrityReport:
    """Fail if any prompt template mentions benchmark names or instance IDs."""
    violations: list[str] = []
    if not prompts_dir.is_dir():
        return IntegrityReport(ok=True)
    for path in sorted(prompts_dir.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for term in _FORBIDDEN_PROMPT_TERMS:
            if term in text:
                violations.append(f"Forbidden benchmark term '{term}' in {path.name}")
    return IntegrityReport(ok=len(violations) == 0, violations=violations)
