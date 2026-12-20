"""Pure diff integrity & test-tampering analyzer (Phase 6)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

IntegrityKind = Literal[
    "test_deleted",
    "test_skipped",
    "assertion_weakened",
    "lint_disabled",
    "debug_leftover",
    "large_diff",
]


class IntegrityFinding(BaseModel):
    """A suspicious diff pattern detected by the tampering/hygiene guard."""

    kind: IntegrityKind
    file: str
    detail: str
    severity: Literal["high", "medium"] = "high"


_TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+|[^/]+[._](?:test|spec)\.(?:py|ts|tsx|js|jsx|go|rs))$"
)
_TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)|^\s*(?:it|test|describe)\s*\(")
_SKIP_PATTERNS = (
    re.compile(r"@pytest\.mark\.(?:skip|skipif|xfail)\b"),
    re.compile(r"@unittest\.skip"),
    re.compile(r"\b(?:it|test|describe)\.(?:skip|only)\s*\("),
    re.compile(r"\bx(?:it|test|describe)\s*\("),
    re.compile(r"\bt\.Skip(?:f|Now)?\s*\("),
    re.compile(r"#\[ignore(?:\s*=|\])"),
)
_LINT_DISABLE_PATTERNS = (
    re.compile(r"#\s*noqa\b"),
    re.compile(r"#\s*type:\s*ignore\b"),
    re.compile(r"//\s*eslint-disable"),
    re.compile(r"/\*\s*eslint-disable"),
    re.compile(r"//\s*@ts-(?:ignore|expect-error|nocheck)\b"),
    re.compile(r"#\[allow\("),
)
_DEBUG_LEFTOVER_PATTERNS = (
    re.compile(r"\bbreakpoint\s*\("),
    re.compile(r"\bpdb\.set_trace\s*\("),
    re.compile(r"\bipdb\.set_trace\s*\("),
    re.compile(r"console\.log\s*\(\s*['\"]DEBUG"),
    re.compile(r"print\s*\(\s*['\"]DEBUG"),
)


def _is_test_file(path: str) -> bool:
    return bool(_TEST_FILE_RE.search(path.replace("\\", "/")))


def analyze_diff_integrity(
    diff_text: str, *, allow_test_edits: bool = False
) -> list[IntegrityFinding]:
    """Scan a unified diff for test tampering, lint suppression, and debug leftovers."""
    findings: list[IntegrityFinding] = []
    if not diff_text.strip():
        return findings

    current_file = ""
    removed_assertions: dict[str, list[str]] = {}
    added_assertions: dict[str, list[str]] = {}

    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            continue
        if line.startswith("--- ") or line.startswith("@@ "):
            continue

        if line.startswith("-") and not line.startswith("---"):
            body = line[1:]
            if _is_test_file(current_file) and not allow_test_edits:
                m = _TEST_DEF_RE.match(body)
                if m:
                    name = m.group(1) or body.strip()[:60]
                    findings.append(
                        IntegrityFinding(
                            kind="test_deleted",
                            file=current_file,
                            detail=f"Removed test definition: {name}",
                            severity="high",
                        )
                    )
                if "assert" in body.lower() or "expect(" in body:
                    removed_assertions.setdefault(current_file, []).append(body.strip())

        elif line.startswith("+") and not line.startswith("+++"):
            body = line[1:]
            if _is_test_file(current_file) and not allow_test_edits:
                for pat in _SKIP_PATTERNS:
                    if pat.search(body):
                        findings.append(
                            IntegrityFinding(
                                kind="test_skipped",
                                file=current_file,
                                detail=f"Added skip/only marker: {body.strip()[:80]}",
                                severity="high",
                            )
                        )
                        break
                if "assert" in body.lower() or "expect(" in body:
                    added_assertions.setdefault(current_file, []).append(body.strip())

            for pat in _LINT_DISABLE_PATTERNS:
                if pat.search(body):
                    findings.append(
                        IntegrityFinding(
                            kind="lint_disabled",
                            file=current_file,
                            detail=f"Added lint/type suppression: {body.strip()[:80]}",
                            severity="high",
                        )
                    )
                    break

            for pat in _DEBUG_LEFTOVER_PATTERNS:
                if pat.search(body):
                    findings.append(
                        IntegrityFinding(
                            kind="debug_leftover",
                            file=current_file,
                            detail=f"Leftover debug statement: {body.strip()[:80]}",
                            severity="medium",
                        )
                    )
                    break

    # Detect weakened assertions: assertEqual -> assertTrue, assert x == y -> assert x, etc.
    for fpath, rem_list in removed_assertions.items():
        add_list = added_assertions.get(fpath, [])
        if len(add_list) < len(rem_list):
            findings.append(
                IntegrityFinding(
                    kind="assertion_weakened",
                    file=fpath,
                    detail=f"Removed {len(rem_list)} assertion(s) and added only {len(add_list)}",
                    severity="high",
                )
            )
            continue
        for rem, add in zip(rem_list, add_list, strict=False):
            if ("assertEqual" in rem or "==" in rem or "toEqual" in rem or "toBe(" in rem) and (
                "assertTrue" in add
                or "toBeTruthy" in add
                or ("==" not in add and "assert " in add and "!=" not in add)
            ):
                findings.append(
                    IntegrityFinding(
                        kind="assertion_weakened",
                        file=fpath,
                        detail=f"Weakened assertion: '{rem[:50]}' -> '{add[:50]}'",
                        severity="high",
                    )
                )

    return findings
