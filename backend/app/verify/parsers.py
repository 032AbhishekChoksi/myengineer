"""Plugin-based verification output parsers, LLM failure renderer, and env-issue detector."""

from __future__ import annotations

import hashlib
import json
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal

from lxml import etree as ET  # type: ignore[import-untyped]
from pydantic import BaseModel, Field

from app.llm.usage import estimate_tokens

FailureCategory = Literal[
    "assertion",
    "exception",
    "import_error",
    "syntax",
    "type_error",
    "timeout",
    "lint",
    "build",
    "unknown",
]


class Frame(BaseModel):
    """A single stack frame normalized to workspace-relative paths."""

    file: str
    line: int | None = None
    function: str | None = None
    in_workspace: bool = True


class Failure(BaseModel):
    """Structured failure extracted from test, lint, typecheck, or build output."""

    id: str
    name: str
    file: str | None = None
    line: int | None = None
    message: str
    exception_type: str | None = None
    stack: list[Frame] = Field(default_factory=list)
    snippet: str | None = None
    category: FailureCategory = "unknown"


class ParsedOutput(BaseModel):
    """Normalized output returned by an OutputParser."""

    summary: str
    failures: list[Failure] = Field(default_factory=list)
    passed_count: int = 0
    failed_count: int = 0


def _failure_id(name: str, message: str) -> str:
    norm_msg = re.sub(r"0x[0-9a-fA-F]+|\d{4,}", "<N>", message.strip())[:200]
    return hashlib.sha256(f"{name}|{norm_msg}".encode()).hexdigest()[:12]


def _classify_message(msg: str, default: FailureCategory = "exception") -> FailureCategory:
    low = msg.lower()
    if "syntaxerror" in low or "indentationerror" in low:
        return "syntax"
    if "importerror" in low or "modulenotfounderror" in low or "cannot find module" in low:
        return "import_error"
    if "typeerror" in low or "ts2" in low or "incompatible type" in low:
        return "type_error"
    if "assertionerror" in low or "assert " in low or "expected" in low:
        return "assertion"
    if "timed out" in low or "timeout" in low:
        return "timeout"
    return default


def _relativize_path(raw_path: str, workspace_root: Path) -> tuple[str, bool]:
    norm = raw_path.replace("\\", "/")
    root_str = workspace_root.resolve().as_posix()
    if norm.startswith(root_str + "/"):
        return norm[len(root_str) + 1 :], True
    if norm.startswith("/workspace/"):
        return norm[len("/workspace/") :], True
    if "site-packages" in norm or "node_modules" in norm or norm.startswith("/usr/"):
        return norm, False
    p = Path(raw_path)
    if not p.is_absolute():
        return norm.lstrip("./"), True
    return norm, False


def _read_snippet(workspace_root: Path, rel_file: str | None, line: int | None) -> str | None:
    if not rel_file or line is None or line < 1:
        return None
    target = (workspace_root / rel_file).resolve()
    try:
        if not target.is_relative_to(workspace_root.resolve()) or not target.is_file():
            return None
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    start = max(1, line - 3)
    end = min(len(lines), line + 3)
    out = []
    for idx in range(start, end + 1):
        marker = ">" if idx == line else " "
        out.append(f"{marker}{idx:4d} | {lines[idx - 1]}")
    return "\n".join(out)


def detect_environment_issue(output: str, exit_code: int | None) -> bool:
    """Distinguish environment/infra issues from workspace code bugs."""
    if exit_code == 0:
        return False
    low = output.lower()
    patterns = (
        "no module named ",
        "command not found",
        "is not recognized as an internal or external command",
        "executable file not found",
        "temporary failure in name resolution",
        "could not find a version that satisfies the requirement",
        "econnrefused",
        "enotfound",
        "permission denied",
        "no space left on device",
        "err_module_not_found",
    )
    # Only treat "no module named X" as env issue if it isn't a local app module
    if "no module named 'app" in low or 'no module named "app' in low:
        return False
    return any(p in low for p in patterns)


class OutputParser(ABC):
    """Plugin interface for verification output parsers."""

    name: str

    @abstractmethod
    def can_parse(self, command: str, output: str) -> bool:
        """Return True if this parser handles the given command/output."""
        ...

    @abstractmethod
    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        """Parse raw output into structured failures and summary."""
        ...


class PytestParser(OutputParser):
    name = "pytest"

    def can_parse(self, command: str, output: str) -> bool:
        return (
            "pytest" in command.lower()
            or "=== test session starts ===" in output
            or "<testsuite" in output
        )

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        stripped = output.strip()
        # 1. pytest-json-report
        if stripped.startswith("{") and '"tests"' in stripped:
            try:
                data: dict[str, Any] = json.loads(stripped)
                summary_obj = data.get("summary", {})
                passed = int(summary_obj.get("passed", 0))
                failed = int(summary_obj.get("failed", 0)) + int(summary_obj.get("error", 0))
                failures: list[Failure] = []
                for t in data.get("tests", []):
                    if t.get("outcome") in ("failed", "error"):
                        nodeid = str(t.get("nodeid", "unknown"))
                        call = t.get("call") or t.get("setup") or {}
                        longrepr = str(call.get("longrepr", ""))[:800]
                        crash = call.get("crash") or {}
                        raw_f = str(crash.get("path", nodeid.split("::")[0]))
                        rel_f, _ = _relativize_path(raw_f, workspace_root)
                        lineno = crash.get("lineno")
                        msg = str(
                            crash.get("message") or longrepr.splitlines()[-1]
                            if longrepr
                            else "Test failed"
                        )
                        failures.append(
                            Failure(
                                id=_failure_id(nodeid, msg),
                                name=nodeid,
                                file=rel_f,
                                line=int(lineno) if isinstance(lineno, int) else None,
                                message=msg[:500],
                                snippet=_read_snippet(
                                    workspace_root,
                                    rel_f,
                                    lineno if isinstance(lineno, int) else None,
                                ),
                                category=_classify_message(msg, "assertion"),
                            )
                        )
                return ParsedOutput(
                    summary=f"{failed} failed, {passed} passed",
                    failures=failures,
                    passed_count=passed,
                    failed_count=failed,
                )
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

        # 2. JUnit XML
        if "<testsuite" in stripped:
            try:
                parser = ET.XMLParser(resolve_entities=False, no_network=True)
                root = ET.fromstring(stripped[stripped.index("<") :].encode("utf-8"), parser=parser)
                suite = root if root.tag == "testsuite" else root.find("testsuite")
                if suite is not None:
                    total = int(suite.attrib.get("tests", 0))
                    fails = int(suite.attrib.get("failures", 0)) + int(
                        suite.attrib.get("errors", 0)
                    )
                    failures = []
                    for tc in suite.findall(".//testcase"):
                        el = tc.find("failure") or tc.find("error")
                        if el is not None:
                            cls = tc.attrib.get("classname", "")
                            tname = tc.attrib.get("name", "test")
                            name = f"{cls}::{tname}".strip(":")
                            msg = el.attrib.get("message", "") or (el.text or "").strip()[:400]
                            failures.append(
                                Failure(
                                    id=_failure_id(name, msg),
                                    name=name,
                                    message=msg[:500],
                                    category=_classify_message(msg, "assertion"),
                                )
                            )
                    return ParsedOutput(
                        summary=f"{fails} failed, {max(0, total - fails)} passed",
                        failures=failures,
                        passed_count=max(0, total - fails),
                        failed_count=fails,
                    )
            except ET.XMLSyntaxError:
                pass

        # 3. Pytest text output (handles FAILED lines, collection ERRORs, tracebacks)
        failures = []
        for m in re.finditer(
            r"^(?:FAILED|ERROR)\s+([^\s]+)(?:\s+-\s+(.*))?$", output, re.MULTILINE
        ):
            nodeid = m.group(1)
            msg = (m.group(2) or "Test failed").strip()
            rel_f = nodeid.split("::")[0]
            line_m = re.search(rf"{re.escape(rel_f)}:(\d+):", output)
            lineno = int(line_m.group(1)) if line_m else None
            exc_m = re.search(
                r"^E\s+([A-Za-z_]\w*(?:Error|Exception)):\s*(.+)$", output, re.MULTILINE
            )
            exc_type = exc_m.group(1) if exc_m else None
            if exc_m and msg == "Test failed":
                msg = f"{exc_type}: {exc_m.group(2)}"
            failures.append(
                Failure(
                    id=_failure_id(nodeid, msg),
                    name=nodeid,
                    file=rel_f,
                    line=lineno,
                    message=msg[:500],
                    exception_type=exc_type,
                    snippet=_read_snippet(workspace_root, rel_f, lineno),
                    category=_classify_message(f"{exc_type or ''} {msg}", "assertion"),
                )
            )

        passed_m = re.search(r"(\d+)\s+passed", output)
        failed_m = re.search(r"(\d+)\s+failed", output)
        err_m = re.search(r"(\d+)\s+error", output)
        passed = int(passed_m.group(1)) if passed_m else 0
        failed = (int(failed_m.group(1)) if failed_m else 0) + (int(err_m.group(1)) if err_m else 0)
        if not failures and exit_code not in (0, None):
            tail = "\n".join(output.strip().splitlines()[-10:])[:500]
            failures.append(
                Failure(
                    id=_failure_id("pytest", tail),
                    name="pytest",
                    message=tail or "pytest exited with non-zero status",
                    category=_classify_message(tail, "exception"),
                )
            )
            failed = max(failed, 1)
        summary = (
            f"{failed} failed, {passed} passed"
            if (failed or passed)
            else ("passed" if exit_code == 0 else "failed")
        )
        return ParsedOutput(
            summary=summary, failures=failures, passed_count=passed, failed_count=failed
        )


class UnittestParser(OutputParser):
    name = "unittest"

    def can_parse(self, command: str, output: str) -> bool:
        return "unittest" in command.lower() or bool(
            re.search(r"^Ran \d+ tests? in ", output, re.MULTILINE)
        )

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        ran_m = re.search(r"Ran (\d+) tests? in", output)
        total = int(ran_m.group(1)) if ran_m else 0
        failures: list[Failure] = []
        for m in re.finditer(
            r"^(?:FAIL|ERROR):\s+([^\n]+)\n-+\n(.*?)(?=\n(?:FAIL|ERROR):|\n-{5,}|\Z)",
            output,
            re.MULTILINE | re.DOTALL,
        ):
            name = m.group(1).strip()
            body = m.group(2).strip()
            file_m = re.search(r'File "([^"]+)", line (\d+)', body)
            rel_f, lineno = (None, None)
            if file_m:
                rel_f, _ = _relativize_path(file_m.group(1), workspace_root)
                lineno = int(file_m.group(2))
            last_line = body.splitlines()[-1] if body else "unittest failure"
            failures.append(
                Failure(
                    id=_failure_id(name, last_line),
                    name=name,
                    file=rel_f,
                    line=lineno,
                    message=last_line[:500],
                    snippet=_read_snippet(workspace_root, rel_f, lineno),
                    category=_classify_message(last_line, "assertion"),
                )
            )
        failed = len(failures)
        passed = max(0, total - failed)
        return ParsedOutput(
            summary=f"{failed} failed, {passed} passed",
            failures=failures,
            passed_count=passed,
            failed_count=failed,
        )


class JestVitestParser(OutputParser):
    name = "jest_vitest"

    def can_parse(self, command: str, output: str) -> bool:
        low = command.lower()
        return "vitest" in low or "jest" in low or '"numFailedTests"' in output or "FAIL " in output

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        stripped = output.strip()
        if stripped.startswith("{") and '"testResults"' in stripped:
            try:
                data: dict[str, Any] = json.loads(stripped)
                passed = int(data.get("numPassedTests", 0))
                failed = int(data.get("numFailedTests", 0))
                failures: list[Failure] = []
                for suite in data.get("testResults", []):
                    rel_f, _ = _relativize_path(str(suite.get("name", "")), workspace_root)
                    for ar in suite.get("assertionResults", []):
                        if ar.get("status") == "failed":
                            name = str(ar.get("fullName") or ar.get("title") or rel_f)
                            msgs = (
                                "\n".join(ar.get("failureMessages", []))[:500] or "Assertion failed"
                            )
                            failures.append(
                                Failure(
                                    id=_failure_id(name, msgs),
                                    name=name,
                                    file=rel_f,
                                    message=msgs,
                                    category=_classify_message(msgs, "assertion"),
                                )
                            )
                return ParsedOutput(
                    summary=f"{failed} failed, {passed} passed",
                    failures=failures,
                    passed_count=passed,
                    failed_count=failed,
                )
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

        failures = []
        for m in re.finditer(r"^\s*(?:FAIL|×|✕)\s+(.+)$", output, re.MULTILINE):
            line = m.group(1).strip()
            failures.append(
                Failure(
                    id=_failure_id(line, line),
                    name=line,
                    file=line.split()[0] if "." in line.split()[0] else None,
                    message=line,
                    category="assertion",
                )
            )
        passed_m = re.search(r"(\d+)\s+passed", output)
        failed_m = re.search(r"(\d+)\s+failed", output)
        passed = int(passed_m.group(1)) if passed_m else 0
        failed = int(failed_m.group(1)) if failed_m else len(failures)
        if not failures and exit_code not in (0, None):
            tail = "\n".join(output.strip().splitlines()[-8:])[:400]
            failures.append(
                Failure(
                    id=_failure_id("js_test", tail),
                    name="js_test",
                    message=tail,
                    category="unknown",
                )
            )
            failed = max(failed, 1)
        return ParsedOutput(
            summary=f"{failed} failed, {passed} passed",
            failures=failures,
            passed_count=passed,
            failed_count=failed,
        )


class TscParser(OutputParser):
    name = "tsc"

    def can_parse(self, command: str, output: str) -> bool:
        return "tsc" in command.lower() or bool(re.search(r"\(\d+,\d+\):\s+error\s+TS\d+:", output))

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        failures: list[Failure] = []
        for m in re.finditer(
            r"^(.+?)\((\d+),(\d+)\):\s+error\s+(TS\d+):\s+(.+)$", output, re.MULTILINE
        ):
            rel_f, _ = _relativize_path(m.group(1).strip(), workspace_root)
            lineno = int(m.group(2))
            code = m.group(4)
            msg = m.group(5).strip()
            failures.append(
                Failure(
                    id=_failure_id(f"{rel_f}:{code}", msg),
                    name=f"{code} ({rel_f}:{lineno})",
                    file=rel_f,
                    line=lineno,
                    message=msg,
                    snippet=_read_snippet(workspace_root, rel_f, lineno),
                    category="type_error",
                )
            )
        return ParsedOutput(
            summary=f"{len(failures)} type error(s)" if failures else "0 type errors",
            failures=failures,
            passed_count=0 if failures else 1,
            failed_count=len(failures),
        )


class RuffParser(OutputParser):
    name = "ruff"

    def can_parse(self, command: str, output: str) -> bool:
        return "ruff" in command.lower()

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        stripped = output.strip()
        failures: list[Failure] = []
        if stripped.startswith("["):
            try:
                items = json.loads(stripped)
                for item in items:
                    rel_f, _ = _relativize_path(str(item.get("filename", "")), workspace_root)
                    loc = item.get("location") or {}
                    lineno = int(loc["row"]) if isinstance(loc.get("row"), int) else None
                    code = str(item.get("code", "RUFF"))
                    msg = str(item.get("message", ""))
                    failures.append(
                        Failure(
                            id=_failure_id(f"{rel_f}:{code}", msg),
                            name=f"{code} ({rel_f}:{lineno or 0})",
                            file=rel_f,
                            line=lineno,
                            message=msg,
                            snippet=_read_snippet(workspace_root, rel_f, lineno),
                            category="lint",
                        )
                    )
                return ParsedOutput(
                    summary=f"{len(failures)} lint issue(s)",
                    failures=failures,
                    passed_count=0 if failures else 1,
                    failed_count=len(failures),
                )
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        for m in re.finditer(r"^([^\s:]+):(\d+):\d+:\s+([A-Z]\d+)\s+(.+)$", output, re.MULTILINE):
            rel_f, _ = _relativize_path(m.group(1), workspace_root)
            lineno = int(m.group(2))
            code = m.group(3)
            msg = m.group(4).strip()
            failures.append(
                Failure(
                    id=_failure_id(f"{rel_f}:{code}", msg),
                    name=f"{code} ({rel_f}:{lineno})",
                    file=rel_f,
                    line=lineno,
                    message=msg,
                    snippet=_read_snippet(workspace_root, rel_f, lineno),
                    category="lint",
                )
            )
        return ParsedOutput(
            summary=f"{len(failures)} lint issue(s)" if failures else "lint passed",
            failures=failures,
            passed_count=0 if failures else 1,
            failed_count=len(failures),
        )


class MypyParser(OutputParser):
    name = "mypy"

    def can_parse(self, command: str, output: str) -> bool:
        return "mypy" in command.lower()

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        failures: list[Failure] = []
        for m in re.finditer(
            r"^([^\s:]+):(\d+)(?::\d+)?:\s+error:\s+(.+?)(?:\s+\[([^\]]+)\])?$",
            output,
            re.MULTILINE,
        ):
            rel_f, _ = _relativize_path(m.group(1), workspace_root)
            lineno = int(m.group(2))
            msg = m.group(3).strip()
            code = m.group(4) or "mypy"
            failures.append(
                Failure(
                    id=_failure_id(f"{rel_f}:{code}", msg),
                    name=f"{code} ({rel_f}:{lineno})",
                    file=rel_f,
                    line=lineno,
                    message=msg,
                    snippet=_read_snippet(workspace_root, rel_f, lineno),
                    category="type_error",
                )
            )
        return ParsedOutput(
            summary=f"{len(failures)} type error(s)" if failures else "typecheck passed",
            failures=failures,
            passed_count=0 if failures else 1,
            failed_count=len(failures),
        )


class GoTestParser(OutputParser):
    name = "go_test"

    def can_parse(self, command: str, output: str) -> bool:
        return "go test" in command.lower() or '"Action":"fail"' in output

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        failures: list[Failure] = []
        passed = 0
        outputs_by_test: dict[str, list[str]] = {}
        is_json = False
        for line in output.splitlines():
            s = line.strip()
            if s.startswith("{") and '"Action"' in s:
                try:
                    ev = json.loads(s)
                    is_json = True
                    tname = str(ev.get("Test") or ev.get("Package") or "go")
                    act = ev.get("Action")
                    if act == "output" and ev.get("Output"):
                        outputs_by_test.setdefault(tname, []).append(str(ev["Output"]))
                    elif act == "pass" and ev.get("Test"):
                        passed += 1
                    elif act == "fail" and ev.get("Test"):
                        msg = "".join(outputs_by_test.get(tname, []))[-400:] or "Go test failed"
                        failures.append(
                            Failure(
                                id=_failure_id(tname, msg),
                                name=tname,
                                message=msg,
                                category="assertion",
                            )
                        )
                except json.JSONDecodeError:
                    continue
        if not is_json:
            for m in re.finditer(r"^--- FAIL:\s+(\S+)", output, re.MULTILINE):
                tname = m.group(1)
                failures.append(
                    Failure(
                        id=_failure_id(tname, "failed"),
                        name=tname,
                        message="Go test failed",
                        category="assertion",
                    )
                )
            passed = len(re.findall(r"^--- PASS:\s+", output, re.MULTILINE))
        return ParsedOutput(
            summary=f"{len(failures)} failed, {passed} passed",
            failures=failures,
            passed_count=passed,
            failed_count=len(failures),
        )


class CargoTestParser(OutputParser):
    name = "cargo_test"

    def can_parse(self, command: str, output: str) -> bool:
        return "cargo test" in command.lower() or "test result: " in output

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        failures: list[Failure] = []
        for m in re.finditer(r"^test\s+(\S+)\s+\.\.\.\s+FAILED", output, re.MULTILINE):
            tname = m.group(1)
            failures.append(
                Failure(
                    id=_failure_id(tname, "FAILED"),
                    name=tname,
                    message="Rust test failed",
                    category="assertion",
                )
            )
        res_m = re.search(r"(\d+)\s+passed;\s+(\d+)\s+failed", output)
        passed = int(res_m.group(1)) if res_m else 0
        failed = int(res_m.group(2)) if res_m else len(failures)
        return ParsedOutput(
            summary=f"{failed} failed, {passed} passed",
            failures=failures,
            passed_count=passed,
            failed_count=failed,
        )


class GenericFallbackParser(OutputParser):
    name = "generic"

    def can_parse(self, command: str, output: str) -> bool:
        return True

    def parse(self, output: str, workspace_root: Path, exit_code: int | None) -> ParsedOutput:
        if exit_code == 0:
            return ParsedOutput(summary="passed", failures=[], passed_count=1, failed_count=0)
        tail = "\n".join(output.strip().splitlines()[-12:])[:600]
        return ParsedOutput(
            summary="command failed",
            failures=[
                Failure(
                    id=_failure_id("unknown", tail),
                    name="command_failure",
                    message=tail or "Command failed with no output",
                    category="unknown",
                )
            ],
            passed_count=0,
            failed_count=1,
        )


DEFAULT_PARSERS: list[OutputParser] = [
    PytestParser(),
    UnittestParser(),
    TscParser(),
    RuffParser(),
    MypyParser(),
    GoTestParser(),
    CargoTestParser(),
    JestVitestParser(),
    GenericFallbackParser(),
]


def parse_verification_output(
    command: str, output: str, workspace_root: Path, exit_code: int | None
) -> ParsedOutput:
    """Select the first matching OutputParser plugin and parse the output."""
    for parser in DEFAULT_PARSERS:
        if parser.can_parse(command, output):
            return parser.parse(output, workspace_root, exit_code)
    return GenericFallbackParser().parse(output, workspace_root, exit_code)


_CATEGORY_RANK: dict[FailureCategory, int] = {
    "syntax": 0,
    "import_error": 1,
    "build": 2,
    "type_error": 3,
    "lint": 4,
    "exception": 5,
    "assertion": 6,
    "timeout": 7,
    "unknown": 8,
}


def render_for_llm(
    summary: str,
    failures: list[Failure],
    *,
    max_tokens: int = 1200,
    model: str = "gpt-4o",
) -> str:
    """Render deduplicated, root-cause-ranked failures within a strict token budget."""
    if not failures:
        return f"Verification passed: {summary}"

    seen_ids: set[str] = set()
    unique: list[Failure] = []
    for f in failures:
        if f.id not in seen_ids:
            seen_ids.add(f.id)
            unique.append(f)

    ranked = sorted(unique, key=lambda f: _CATEGORY_RANK.get(f.category, 9))
    lines: list[str] = [f"Verification failed: {summary} ({len(ranked)} unique failure(s))"]
    for idx, f in enumerate(ranked, start=1):
        loc = f"{f.file}:{f.line}" if f.file and f.line else (f.file or "unknown")
        block = [f"\n[{idx}] {f.category.upper()} {f.name} @ {loc}", f"Message: {f.message}"]
        ws_frames = [fr for fr in f.stack if fr.in_workspace]
        collapsed = len(f.stack) - len(ws_frames)
        if ws_frames:
            block.append(
                "Stack (workspace): "
                + " -> ".join(f"{fr.file}:{fr.line or '?'}" for fr in ws_frames[:5])
                + (f" (+{collapsed} third-party frames)" if collapsed > 0 else "")
            )
        if f.snippet:
            block.append(f"```\n{f.snippet}\n```")
        candidate = "\n".join(block)
        if estimate_tokens("\n".join(lines) + candidate, model) > max_tokens:
            lines.append(
                f"\n... ({len(ranked) - idx + 1} more failure(s) omitted for token budget)"
            )
            break
        lines.append(candidate)
    return "\n".join(lines)
