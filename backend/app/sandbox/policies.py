"""Data-driven command policy evaluator (defense-in-depth over the sandbox)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

PolicyDecision = Literal["allow", "require_approval", "deny"]

_DEFAULT_POLICY_PATH = Path(__file__).resolve().parent / "policies.yaml"


class PolicyResult(BaseModel):
    """Result of evaluating a shell command against the command policy."""

    decision: PolicyDecision
    rule_id: str | None = None
    reason: str = ""


def _deobfuscate_command(cmd: str) -> str:
    """Normalize common shell obfuscation tricks before regex matching.

    Collapses backslash-escaped characters inside words (e.g. `su\\do` -> `sudo`),
    strips empty/adjacent quotes (`r""m` -> `rm`, `'cu''rl'` -> `curl`),
    and normalizes whitespace.
    """
    # Collapse line continuations
    text = cmd.replace("\\\n", " ")
    # Strip empty quote pairs: "" or ''
    text = text.replace('""', "").replace("''", "")
    # Strip quotes around single/short alphanumeric tokens like 'su''do' or "rm"
    text = re.sub(r"""['"]([a-zA-Z0-9_./-]+)['"]""", r"\1", text)
    # Remove backslash before alphanumeric characters (e.g. c\url -> curl)
    text = re.sub(r"\\([a-zA-Z0-9])", r"\1", text)
    # Collapse multiple spaces/tabs
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text


class CommandPolicy:
    """Evaluates shell commands against YAML-configured deny and approval rules."""

    def __init__(self, policy_path: Path | None = None) -> None:
        path = policy_path or _DEFAULT_POLICY_PATH
        raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        self._deny: list[tuple[str, re.Pattern[str], str]] = [
            (
                str(item["id"]),
                re.compile(str(item["pattern"]), re.IGNORECASE),
                str(item.get("reason", "Command denied by policy")),
            )
            for item in (raw.get("deny_patterns") or [])
        ]
        self._require_approval: list[tuple[str, re.Pattern[str], str]] = [
            (
                str(item["id"]),
                re.compile(str(item["pattern"]), re.IGNORECASE),
                str(item.get("reason", "Command requires user approval")),
            )
            for item in (raw.get("require_approval_patterns") or [])
        ]

    def evaluate(self, command: str) -> PolicyResult:
        """Evaluate a shell command, checking both raw and deobfuscated forms."""
        candidates = [command, _deobfuscate_command(command)]
        for candidate in candidates:
            for rule_id, pattern, reason in self._deny:
                if pattern.search(candidate):
                    return PolicyResult(decision="deny", rule_id=rule_id, reason=reason)

        for candidate in candidates:
            for rule_id, pattern, reason in self._require_approval:
                if pattern.search(candidate):
                    return PolicyResult(decision="require_approval", rule_id=rule_id, reason=reason)

        return PolicyResult(decision="allow", reason="Command allowed by policy")
