"""VerificationRunner: executes verification commands in the sandbox and parses results."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.core.events import (
    EventBus,
    FlakyTestDetectedEvent,
    VerificationFinishedEvent,
    VerificationOutputDeltaEvent,
    VerificationStartedEvent,
)
from app.sandbox.base import Sandbox, Stream
from app.verify.parsers import (
    Failure,
    detect_environment_issue,
    parse_verification_output,
)

VerificationKind = Literal["test", "lint", "typecheck", "build", "run"]
VerificationStatus = Literal["passed", "failed", "error", "timeout"]


class VerificationResult(BaseModel):
    """Structured outcome of a verification run."""

    kind: VerificationKind
    command: str
    status: VerificationStatus
    exit_code: int | None = None
    duration_ms: int = 0
    summary: str
    failures: list[Failure] = Field(default_factory=list)
    raw_output_ref: str = ""
    flaky_suspected: bool = False
    environment_issue: bool = False


class VerificationRunner:
    """Runs test/lint/typecheck/build commands through Sandbox and emits structured events."""

    def __init__(self, *, artifacts_dir: Path | None = None) -> None:
        self._artifacts_dir = artifacts_dir

    def _save_raw_output(self, task_id: uuid.UUID, run_id: str, raw: str) -> str:
        if self._artifacts_dir is None:
            return f"mem://{task_id}/{run_id}.log"
        out_dir = self._artifacts_dir / str(task_id) / "verifications"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{run_id}.log"
        out_path.write_text(raw, encoding="utf-8", errors="replace")
        return str(out_path)

    async def run(
        self,
        *,
        kind: VerificationKind,
        command: str,
        sandbox: Sandbox,
        workspace_root: Path,
        task_id: uuid.UUID,
        event_bus: EventBus | None = None,
        cwd: str = "/workspace",
        timeout_s: int = 120,
        env: dict[str, str] | None = None,
        rerun_flaky: bool = True,
    ) -> VerificationResult:
        run_id = uuid.uuid4().hex[:12]
        if event_bus is not None:
            await event_bus.emit(
                task_id,
                VerificationStartedEvent(run_id=run_id, kind=kind, command=command),
            )

        async def _on_out(stream: Stream, chunk: bytes) -> None:
            if event_bus is not None:
                await event_bus.emit(
                    task_id,
                    VerificationOutputDeltaEvent(
                        run_id=run_id,
                        stream=stream,
                        delta=chunk.decode("utf-8", errors="replace"),
                    ),
                )

        exec_res = await sandbox.exec(
            command, cwd=cwd, timeout_s=timeout_s, env=env, on_output=_on_out
        )
        raw = exec_res.stdout
        if exec_res.stderr:
            raw = f"{raw}\n{exec_res.stderr}".strip() if raw else exec_res.stderr

        raw_ref = self._save_raw_output(task_id, run_id, raw)
        parsed = parse_verification_output(command, raw, workspace_root, exec_res.exit_code)
        env_issue = detect_environment_issue(raw, exec_res.exit_code)

        status: VerificationStatus
        if exec_res.timed_out:
            status = "timeout"
        elif exec_res.exit_code == 0 and parsed.failed_count == 0:
            status = "passed"
        elif env_issue:
            status = "error"
        else:
            status = "failed"

        flaky_suspected = False
        if rerun_flaky and kind == "test" and status == "failed" and not env_issue:
            re_res = await sandbox.exec(command, cwd=cwd, timeout_s=timeout_s, env=env)
            re_raw = re_res.stdout + ("\n" + re_res.stderr if re_res.stderr else "")
            re_parsed = parse_verification_output(command, re_raw, workspace_root, re_res.exit_code)
            if re_res.exit_code == 0 and re_parsed.failed_count == 0:
                flaky_suspected = True
                if event_bus is not None:
                    await event_bus.emit(
                        task_id,
                        FlakyTestDetectedEvent(
                            run_id=run_id,
                            command=command,
                            failure_names=[f.name for f in parsed.failures[:5]],
                        ),
                    )

        result = VerificationResult(
            kind=kind,
            command=command,
            status=status,
            exit_code=exec_res.exit_code,
            duration_ms=exec_res.duration_ms,
            summary=parsed.summary,
            failures=parsed.failures,
            raw_output_ref=raw_ref,
            flaky_suspected=flaky_suspected,
            environment_issue=env_issue,
        )

        if event_bus is not None:
            await event_bus.emit(
                task_id,
                VerificationFinishedEvent(
                    run_id=run_id,
                    kind=kind,
                    status=status,
                    summary=parsed.summary,
                    duration_ms=exec_res.duration_ms,
                    failure_count=len(parsed.failures),
                    flaky_suspected=flaky_suspected,
                    environment_issue=env_issue,
                ),
            )
        return result
