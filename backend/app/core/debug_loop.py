"""Bounded test-driven debug/patch loop (Reproduce -> Diagnose -> Patch -> Verify -> Decide)."""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Literal

import anyio
import yaml
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.agent_loop import ApprovalWaiter, run_agent_loop
from app.core.budget import TaskBudgets
from app.core.events import (
    AttemptRolledBackEvent,
    DebugLoopStartedEvent,
    DiagnosisSubmittedEvent,
    EventBus,
    FailureReportCreatedEvent,
    FixAttemptFinishedEvent,
    FixAttemptStartedEvent,
    IntegrityFlagRaisedEvent,
    RegressionDetectedEvent,
)
from app.core.snapshots import commit_step_snapshot, ensure_git_repo
from app.db.models import FixAttempt, IntegrityFlag, VerificationRun
from app.llm.gateway import LLMGateway
from app.sandbox.base import Sandbox
from app.sandbox.policies import CommandPolicy
from app.tools.registry import ToolRegistry
from app.verify.baseline import compare_baseline
from app.verify.parsers import Failure, render_for_llm
from app.verify.profile import ProjectProfile
from app.verify.runner import VerificationResult, VerificationRunner
from app.verify.tamper import analyze_diff_integrity


class Hypothesis(BaseModel):
    id: str
    statement: str
    evidence: str
    confidence: float = Field(ge=0.0, le=1.0)
    how_to_confirm: str


class Diagnosis(BaseModel):
    """Structured root-cause diagnosis persisted per fix attempt."""

    symptoms: list[str]
    root_cause_hypotheses: list[Hypothesis]
    chosen: str
    planned_change: str
    risk: Literal["low", "medium", "high"] = "low"


class FailureReport(BaseModel):
    """Structured escalation report produced when debug attempts are exhausted."""

    failure_id: str
    summary: str
    attempts_used: int
    attempted_hypotheses: list[str] = Field(default_factory=list)
    remaining_failures: list[str] = Field(default_factory=list)
    unblock_guidance: str
    rollback_commit_sha: str | None = None


class DebugConfig(BaseModel):
    max_attempts_per_failure: int = 4
    max_debug_steps_per_attempt: int = 10
    max_total_debug_tokens: int = 80_000
    per_failure_wall_clock_s: int = 300
    diff_similarity_threshold: float = 0.90
    large_diff_line_ratio: float = 0.65
    retention_days: int = 14


def load_debug_config(path: Path | None = None) -> DebugConfig:
    cfg_path = path or (Path(__file__).resolve().parent.parent.parent / "config" / "debug.yaml")
    if not cfg_path.is_file():
        return DebugConfig()
    try:
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if isinstance(raw, dict) and isinstance(raw.get("debug"), dict):
            return DebugConfig.model_validate(raw["debug"])
    except Exception as exc:
        import structlog

        structlog.get_logger(__name__).debug("load_debug_config_failed", error=str(exc))
    return DebugConfig()


def compute_diff_similarity(diff_a: str, diff_b: str) -> float:
    """Compute normalized line-level similarity between two unified diffs (0..1)."""
    a = "\n".join(
        line.strip()
        for line in diff_a.splitlines()
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    )
    b = "\n".join(
        line.strip()
        for line in diff_b.splitlines()
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    )
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def normalize_diff_hash(diff_text: str) -> str:
    norm = "\n".join(line.rstrip() for line in diff_text.strip().splitlines())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def is_oscillating(failure_sets: list[frozenset[str]]) -> bool:
    """Detect A -> B -> A oscillation across consecutive debug attempts."""
    if len(failure_sets) < 3:
        return False
    latest = failure_sets[-1]
    if not latest:
        return False
    # Check if latest exact non-empty failure set appeared earlier after a different set
    for idx in range(len(failure_sets) - 2):
        if failure_sets[idx] == latest and any(
            failure_sets[mid] != latest for mid in range(idx + 1, len(failure_sets) - 1)
        ):
            return True
    return False


async def git_head_sha(workspace_root: Path) -> str | None:
    def _run() -> str | None:
        git = shutil.which("git") or "git"
        cp = subprocess.run(  # noqa: S603
            [git, "rev-parse", "HEAD"],
            cwd=str(workspace_root),
            capture_output=True,
            text=True,
            check=False,
        )
        return cp.stdout.strip() if cp.returncode == 0 and cp.stdout.strip() else None

    return await anyio.to_thread.run_sync(_run)


async def git_diff_since(workspace_root: Path, base_sha: str | None) -> str:
    def _run() -> str:
        git = shutil.which("git") or "git"
        cmd = [git, "diff", base_sha] if base_sha else [git, "diff"]
        cp = subprocess.run(  # noqa: S603
            cmd,
            cwd=str(workspace_root),
            capture_output=True,
            text=True,
            check=False,
        )
        return cp.stdout if cp.returncode == 0 else ""

    return await anyio.to_thread.run_sync(_run)


async def git_rollback_to(workspace_root: Path, commit_sha: str) -> bool:
    def _run() -> bool:
        git = shutil.which("git") or "git"
        cp = subprocess.run(  # noqa: S603
            [git, "reset", "--hard", commit_sha],
            cwd=str(workspace_root),
            capture_output=True,
            text=True,
            check=False,
        )
        subprocess.run(  # noqa: S603
            [git, "clean", "-fd"], cwd=str(workspace_root), capture_output=True, check=False
        )
        return cp.returncode == 0

    return await anyio.to_thread.run_sync(_run)


class DebugLoopOutcome(BaseModel):
    """Outcome of running the bounded debug loop."""

    fixed: bool
    attempts_used: int = 0
    kept_partial_progress: bool = False
    environment_issue: bool = False
    flaky_suspected: bool = False
    integrity_blocked: bool = False
    failure_report: FailureReport | None = None
    last_verification: VerificationResult | None = None
    tokens_used: int = 0
    cost_usd: float = 0.0


async def run_debug_loop(
    *,
    task_id: uuid.UUID,
    project_id: uuid.UUID,
    step_id: str | None,
    goal: str,
    model: str,
    workspace_root: Path,
    profile: ProjectProfile,
    session_factory: async_sessionmaker[AsyncSession],
    gateway: LLMGateway,
    sandbox: Sandbox,
    registry: ToolRegistry,
    event_bus: EventBus,
    policy: CommandPolicy,
    runner: VerificationRunner,
    cancel_event: asyncio.Event,
    wait_for_approval: ApprovalWaiter,
    baseline_failures: list[Failure] | None = None,
    verify_command: str | None = None,
    tool_allowlist: list[str] | None = None,
    allow_test_edits: bool = False,
    config: DebugConfig | None = None,
    process_manager: Any = None,
) -> DebugLoopOutcome:
    """Execute Reproduce -> Diagnose -> Patch -> Verify -> Decide for a failing target."""
    cfg = config or load_debug_config()
    await ensure_git_repo(workspace_root)
    t_start = time.monotonic()

    test_cmds = profile.commands.get("test", [])
    cmd = verify_command or (test_cmds[0].command if test_cmds else "pytest -q")

    # Phase A: REPRODUCE
    initial_res = await runner.run(
        kind="test",
        command=cmd,
        sandbox=sandbox,
        workspace_root=workspace_root,
        task_id=task_id,
        event_bus=event_bus,
    )
    if initial_res.status == "passed":
        return DebugLoopOutcome(fixed=True, last_verification=initial_res)
    if initial_res.flaky_suspected:
        return DebugLoopOutcome(fixed=False, flaky_suspected=True, last_verification=initial_res)
    if initial_res.environment_issue:
        return DebugLoopOutcome(
            fixed=False,
            environment_issue=True,
            last_verification=initial_res,
            failure_report=FailureReport(
                failure_id="env_issue",
                summary=f"Environment issue detected while running '{cmd}': {initial_res.summary}",
                attempts_used=0,
                remaining_failures=[f.message for f in initial_res.failures],
                unblock_guidance="Install missing dependencies or fix runtime environment.",
            ),
        )

    primary_failure = (
        initial_res.failures[0]
        if initial_res.failures
        else Failure(id="unknown_fail", name=cmd, message=initial_res.summary)
    )
    await event_bus.emit(
        task_id,
        DebugLoopStartedEvent(
            failure_id=primary_failure.id,
            failure_name=primary_failure.name,
            max_attempts=cfg.max_attempts_per_failure,
        ),
    )

    baseline_list = baseline_failures or []
    prev_ids: frozenset[str] = frozenset(f.id for f in initial_res.failures)
    failure_history: list[frozenset[str]] = [prev_ids]
    prior_diffs: list[str] = []
    failed_patch_hashes: set[str] = set()
    tried_and_failed: list[dict[str, Any]] = []
    total_tokens = 0
    total_cost = 0.0
    kept_partial = False
    last_res = initial_res

    for attempt_no in range(1, cfg.max_attempts_per_failure + 1):
        if cancel_event.is_set() or (time.monotonic() - t_start) > cfg.per_failure_wall_clock_s:
            break
        if total_tokens >= cfg.max_total_debug_tokens:
            break

        await event_bus.emit(
            task_id,
            FixAttemptStartedEvent(failure_id=primary_failure.id, attempt_no=attempt_no),
        )
        checkpoint_sha = await git_head_sha(workspace_root)
        submitted_diag: dict[str, Any] | None = None

        async def _on_diag(payload: dict[str, Any], _att: int = attempt_no) -> str | None:
            nonlocal submitted_diag
            submitted_diag = payload
            await event_bus.emit(
                task_id,
                DiagnosisSubmittedEvent(
                    attempt_no=_att,
                    chosen_hypothesis=str(payload.get("chosen", "")),
                    planned_change=str(payload.get("planned_change", "")),
                    risk=str(payload.get("risk", "low")),
                ),
            )
            return None

        rendered = render_for_llm(last_res.summary, last_res.failures)
        tried_text = ""
        if tried_and_failed:
            tried_text = "\n## Tried and Failed (do NOT repeat)\n" + "\n".join(
                f"- Attempt {t['attempt_no']} ({t['outcome']}): "
                f"{t['hypothesis']} [diff_hash={t['diff_hash']}]"
                for t in tried_and_failed
            )
        extra_ctx = (
            f"## Debug Mode (Attempt {attempt_no}/{cfg.max_attempts_per_failure})\n"
            f"Target failure: {primary_failure.name} (id={primary_failure.id})\n"
            f"Verify command: `{cmd}`\n"
            "You MUST call `submit_diagnosis` before any patch tool "
            "(`edit_file`, `write_file`, `apply_patch`).\n"
            f"{rendered}{tried_text}"
        )

        # Phase B & C: Diagnose & Patch
        loop_res = await run_agent_loop(
            task_id=task_id,
            project_id=project_id,
            goal=f"Fix failing verification: {primary_failure.name} (goal: {goal})",
            model=model,
            workspace_root=workspace_root,
            session_factory=session_factory,
            gateway=gateway,
            sandbox=sandbox,
            registry=registry,
            event_bus=event_bus,
            policy=policy,
            budgets=TaskBudgets(max_steps=cfg.max_debug_steps_per_attempt),
            cancel_event=cancel_event,
            wait_for_approval=wait_for_approval,
            tool_allowlist=tool_allowlist,
            step_mode=True,
            extra_system_context=extra_ctx,
            process_manager=process_manager,
            require_diagnosis_before_patch=True,
            on_submit_diagnosis=_on_diag,
            failed_patch_hashes=failed_patch_hashes,
        )
        total_tokens += loop_res.input_tokens + loop_res.output_tokens
        total_cost += loop_res.cost_usd

        # Ensure working tree changes are committed/diffed cleanly
        diff_text = await git_diff_since(workspace_root, checkpoint_sha)
        if not diff_text and loop_res.changed_files and checkpoint_sha:
            # Changes may already be committed by agent_loop step snapshot
            diff_text = await git_diff_since(workspace_root, checkpoint_sha)

        diff_hash = normalize_diff_hash(diff_text) if diff_text else ""

        # Reject duplicate/near-identical failed patches
        if diff_text and any(
            compute_diff_similarity(diff_text, prev) >= cfg.diff_similarity_threshold
            for prev in prior_diffs
        ):
            if checkpoint_sha:
                await git_rollback_to(workspace_root, checkpoint_sha)
                await event_bus.emit(
                    task_id,
                    AttemptRolledBackEvent(
                        attempt_no=attempt_no,
                        commit_sha=checkpoint_sha,
                        reason="Patch matched previously failed attempt",
                    ),
                )
            async with session_factory() as session:
                session.add(
                    FixAttempt(
                        task_id=task_id,
                        step_id=step_id,
                        failure_id=primary_failure.id,
                        attempt_no=attempt_no,
                        diagnosis_json=submitted_diag or {},
                        diff_text=diff_text,
                        diff_hash=diff_hash,
                        outcome="rejected",
                        commit_sha=checkpoint_sha,
                        rolled_back=True,
                        tokens=loop_res.input_tokens + loop_res.output_tokens,
                        cost_usd=loop_res.cost_usd,
                    )
                )
                await session.commit()
            tried_and_failed.append(
                {
                    "attempt_no": attempt_no,
                    "outcome": "rejected",
                    "hypothesis": (submitted_diag or {}).get("planned_change", "duplicate patch"),
                    "diff_hash": diff_hash,
                }
            )
            await event_bus.emit(
                task_id,
                FixAttemptFinishedEvent(
                    failure_id=primary_failure.id,
                    attempt_no=attempt_no,
                    outcome="rejected",
                    summary="Rejected near-identical failed patch.",
                ),
            )
            continue

        # Integrity / tampering guard
        integrity_findings = analyze_diff_integrity(diff_text, allow_test_edits=allow_test_edits)
        if integrity_findings:
            async with session_factory() as session:
                for fnd in integrity_findings:
                    row = IntegrityFlag(
                        task_id=task_id,
                        kind=fnd.kind,
                        file_path=fnd.file,
                        detail=fnd.detail,
                        status="flagged",
                    )
                    session.add(row)
                    await session.flush()
                    await event_bus.emit(
                        task_id,
                        IntegrityFlagRaisedEvent(
                            flag_id=str(row.id),
                            kind=fnd.kind,
                            file=fnd.file,
                            detail=fnd.detail,
                        ),
                    )
                await session.commit()

        # Phase D: VERIFY (targeted -> related)
        ver_res = await runner.run(
            kind="test",
            command=cmd,
            sandbox=sandbox,
            workspace_root=workspace_root,
            task_id=task_id,
            event_bus=event_bus,
        )
        last_res = ver_res
        comp = compare_baseline(baseline_list, ver_res.failures)

        async with session_factory() as session:
            vrow = VerificationRun(
                task_id=task_id,
                project_id=project_id,
                step_id=step_id,
                kind=ver_res.kind,
                command=ver_res.command,
                status=ver_res.status,
                exit_code=ver_res.exit_code,
                duration_ms=ver_res.duration_ms,
                summary=ver_res.summary,
                results_json={"failures": [f.model_dump() for f in ver_res.failures]},
                raw_output_path=ver_res.raw_output_ref,
            )
            session.add(vrow)
            await session.flush()
            vrun_id = vrow.id
            await session.commit()

        if comp.has_regressions:
            await event_bus.emit(
                task_id,
                RegressionDetectedEvent(
                    new_failure_count=len(comp.new_failures),
                    names=[f.name for f in comp.new_failures[:5]],
                ),
            )

        curr_ids = frozenset(f.id for f in ver_res.failures)
        failure_history.append(curr_ids)

        if ver_res.status == "passed" and not comp.has_regressions and not integrity_findings:
            await commit_step_snapshot(workspace_root, attempt_no, f"fix attempt {attempt_no}")
            async with session_factory() as session:
                session.add(
                    FixAttempt(
                        task_id=task_id,
                        step_id=step_id,
                        failure_id=primary_failure.id,
                        attempt_no=attempt_no,
                        diagnosis_json=submitted_diag or {},
                        diff_text=diff_text,
                        diff_hash=diff_hash,
                        outcome="fixed",
                        verification_run_id=vrun_id,
                        rolled_back=False,
                        tokens=loop_res.input_tokens + loop_res.output_tokens,
                        cost_usd=loop_res.cost_usd,
                    )
                )
                await session.commit()
            await event_bus.emit(
                task_id,
                FixAttemptFinishedEvent(
                    failure_id=primary_failure.id,
                    attempt_no=attempt_no,
                    outcome="fixed",
                    summary=ver_res.summary,
                ),
            )
            return DebugLoopOutcome(
                fixed=True,
                attempts_used=attempt_no,
                kept_partial_progress=kept_partial,
                last_verification=ver_res,
                tokens_used=total_tokens,
                cost_usd=total_cost,
            )

        # Phase E: DECIDE — partial progress vs rollback
        outcome_label = "no_change"
        rolled_back = False
        if integrity_findings:
            outcome_label = "rejected"
            if checkpoint_sha:
                await git_rollback_to(workspace_root, checkpoint_sha)
                rolled_back = True
        elif len(curr_ids) < len(prev_ids) and not comp.has_regressions:
            outcome_label = "partial"
            kept_partial = True
            prev_ids = curr_ids
            await commit_step_snapshot(workspace_root, attempt_no, f"partial fix {attempt_no}")
        else:
            outcome_label = "worse" if len(curr_ids) > len(prev_ids) else "no_change"
            if checkpoint_sha:
                await git_rollback_to(workspace_root, checkpoint_sha)
                rolled_back = True
                await event_bus.emit(
                    task_id,
                    AttemptRolledBackEvent(
                        attempt_no=attempt_no,
                        commit_sha=checkpoint_sha,
                        reason=f"Attempt outcome: {outcome_label}",
                    ),
                )

        if diff_text:
            prior_diffs.append(diff_text)
            failed_patch_hashes.add(diff_hash)

        async with session_factory() as session:
            session.add(
                FixAttempt(
                    task_id=task_id,
                    step_id=step_id,
                    failure_id=primary_failure.id,
                    attempt_no=attempt_no,
                    diagnosis_json=submitted_diag or {},
                    diff_text=diff_text,
                    diff_hash=diff_hash,
                    outcome=outcome_label,
                    verification_run_id=vrun_id,
                    commit_sha=checkpoint_sha,
                    rolled_back=rolled_back,
                    tokens=loop_res.input_tokens + loop_res.output_tokens,
                    cost_usd=loop_res.cost_usd,
                )
            )
            await session.commit()

        tried_and_failed.append(
            {
                "attempt_no": attempt_no,
                "outcome": outcome_label,
                "hypothesis": (submitted_diag or {}).get("planned_change", "no diagnosis"),
                "diff_hash": diff_hash,
            }
        )
        await event_bus.emit(
            task_id,
            FixAttemptFinishedEvent(
                failure_id=primary_failure.id,
                attempt_no=attempt_no,
                outcome=outcome_label,
                summary=ver_res.summary,
            ),
        )

        if is_oscillating(failure_history):
            break

    report = FailureReport(
        failure_id=primary_failure.id,
        summary=(
            f"Debug loop exhausted after {len(tried_and_failed)} attempt(s): {last_res.summary}"
        ),
        attempts_used=len(tried_and_failed),
        attempted_hypotheses=[str(t["hypothesis"]) for t in tried_and_failed],
        remaining_failures=[f"{f.name}: {f.message}" for f in last_res.failures[:8]],
        unblock_guidance="Review remaining failures and provide guidance or fix manually.",
        rollback_commit_sha=await git_head_sha(workspace_root),
    )
    await event_bus.emit(
        task_id,
        FailureReportCreatedEvent(
            failure_id=report.failure_id,
            attempts_used=report.attempts_used,
            summary=report.summary,
        ),
    )
    return DebugLoopOutcome(
        fixed=False,
        attempts_used=len(tried_and_failed),
        kept_partial_progress=kept_partial,
        failure_report=report,
        last_verification=last_res,
        tokens_used=total_tokens,
        cost_usd=total_cost,
    )
