"""Headless evaluation runner reusing the production orchestrator/agent_loop."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import anyio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.config import Settings
from app.core.agent_loop import run_agent_loop
from app.core.budget import TaskBudgets
from app.core.events import EventBus
from app.db.models import Approval, Project, Task, utcnow
from app.llm.base import LLMProvider
from app.llm.gateway import LLMGateway
from app.llm.registry import ModelRegistry
from app.llm.usage import UsageService
from app.sandbox.fake_sandbox import FakeSandbox
from app.sandbox.policies import CommandPolicy
from app.services.credential_service import CredentialService
from app.tools.registry import create_default_registry
from evals.replay import ReplayGatewayProvider
from evals.schemas import Case, CaseResult, Manifest, RunConfig, TaskOutcome
from evals.stats import classify_failure, exact_mcnemar_p, paired_bootstrap_ci, wilson_ci
from evals.suites import load_suite


async def run_task(
    workspace: Path,
    goal: str,
    config: RunConfig,
    *,
    provider: LLMProvider | None = None,
    cache_dir: Path | None = None,
    tmp_db_dir: Path | None = None,
) -> TaskOutcome:
    """Headless entry point invoking the production agent loop with EvalPolicy."""
    await anyio.to_thread.run_sync(lambda: workspace.mkdir(parents=True, exist_ok=True))
    db_root = tmp_db_dir or workspace
    db_path = db_root / f".eval_{uuid.uuid4().hex[:8]}.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sf: async_sessionmaker[AsyncSession] = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    try:
        settings = Settings(
            app_env="test", app_mode="local", data_dir=db_root, sandbox_backend="fake"
        )
        registry = ModelRegistry()
        event_bus = EventBus(sf, coalesce_ms=0)
        sandbox = FakeSandbox(workspace_root=workspace)
        tools = create_default_registry()
        policy = CommandPolicy()

        overrides: dict[str, LLMProvider] = {}
        if provider is not None:
            wrapped: LLMProvider = (
                ReplayGatewayProvider(
                    inner=provider,
                    cache_dir=cache_dir or (db_root / "replay_cache"),
                    mode=config.replay_mode,
                )
                if config.replay_mode != "passthrough"
                else provider
            )
            prov_name = config.model.split("/", 1)[0] if "/" in config.model else "fake"
            overrides[prov_name] = wrapped
        elif config.replay_mode == "replay":
            prov_name = config.model.split("/", 1)[0] if "/" in config.model else "fake"
            overrides[prov_name] = ReplayGatewayProvider(
                inner=None,
                cache_dir=cache_dir or (db_root / "replay_cache"),
                mode="replay",
            )

        async with sf() as session:
            proj = Project(
                name=f"eval-{uuid.uuid4().hex[:8]}",
                workspace_path=str(workspace),
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            session.add(proj)
            await session.flush()
            task = Task(
                project_id=proj.id,
                goal=goal,
                model=config.model,
                created_at=utcnow(),
            )
            session.add(task)
            await session.commit()
            proj_id = proj.id
            task_id = task.id

        async def _auto_approve(
            approval: Approval,
        ) -> tuple[Literal["approved", "denied", "expired"], str | None]:
            if config.eval_policy.deny_push_and_deploy and approval.tool_name in {
                "push_branch",
                "create_pull_request",
            }:
                return "denied", "Denied by EvalPolicy"
            return (
                "approved" if config.eval_policy.auto_approve_sandbox else "denied",
                "EvalPolicy",
            )

        async with sf() as session:
            gw = LLMGateway(
                settings=settings,
                registry=registry,
                credentials=CredentialService(
                    session=session, settings=settings, registry=registry
                ),
                usage_service=UsageService(session=session),
                provider_overrides=overrides,
            )
            res = await run_agent_loop(
                task_id=task_id,
                project_id=proj_id,
                workspace_root=workspace,
                goal=goal,
                model=config.model,
                gateway=gw,
                sandbox=sandbox,
                registry=tools,
                policy=policy,
                event_bus=event_bus,
                session_factory=sf,
                budgets=TaskBudgets(
                    max_cost_usd=config.max_cost_usd, max_wall_clock_s=config.per_case_timeout_s
                ),
                cancel_event=asyncio.Event(),
                wait_for_approval=_auto_approve,
            )

        events = [e.model_dump(mode="json") for e in await event_bus.get_events(task_id)]
        return TaskOutcome(
            status=res.status,
            summary=res.summary or "",
            cost_usd=res.cost_usd,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            steps=res.steps,
            events=events,
            error=res.error,
        )
    finally:
        await engine.dispose()
        db_path.unlink(missing_ok=True)


def _git_info() -> tuple[str, bool]:
    git_exe = shutil.which("git") or "git"
    try:
        sha = subprocess.check_output([git_exe, "rev-parse", "HEAD"], text=True).strip()  # noqa: S603
        dirty = bool(
            subprocess.check_output([git_exe, "status", "--porcelain"], text=True).strip()  # noqa: S603
        )
        return sha, dirty
    except Exception:
        return "unknown", False


class EvalRunner:
    """Crash-safe, resumable evaluation runner writing canonical filesystem artifacts."""

    def __init__(self, runs_dir: Path) -> None:
        self.runs_dir = runs_dir
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def _load_completed_keys(self, results_path: Path) -> set[tuple[str, int]]:
        completed: set[tuple[str, int]] = set()
        if not results_path.is_file():
            return completed
        for line in results_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = CaseResult.model_validate_json(line)
            completed.add((row.case_id, row.repeat_idx))
        return completed

    async def execute_run(
        self,
        *,
        run_id: str,
        config: RunConfig,
        case_runner: Callable[[Case, int, Path], CaseResult] | None = None,
        provider: LLMProvider | None = None,
    ) -> Manifest:
        rdir = self.run_dir(run_id)
        for sub in ("trajectories", "patches", "logs", "reports"):
            (rdir / sub).mkdir(parents=True, exist_ok=True)

        sha, dirty = _git_info()
        cfg_hash = hashlib.sha256(config.model_dump_json().encode("utf-8")).hexdigest()[:16]
        manifest = Manifest(
            run_id=run_id,
            git_sha=sha,
            git_dirty=dirty,
            suite=config.suite,
            split=config.split,
            config=config,
            config_hash=cfg_hash,
            prompt_versions={"agent": "v1"},
            python_version=platform.python_version(),
        )
        manifest_path = rdir / "manifest.json"
        if not manifest_path.exists():
            manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

        results_path = rdir / "results.jsonl"
        completed = self._load_completed_keys(results_path)
        cases = load_suite(config.suite, split=config.split)
        total_cost = 0.0
        for line in (
            results_path.read_text(encoding="utf-8").splitlines() if results_path.is_file() else []
        ):
            if line.strip():
                total_cost += CaseResult.model_validate_json(line).cost_usd

        for case in cases:
            for rep in range(config.repeats):
                if (case.case_id, rep) in completed:
                    continue
                if total_cost >= config.max_cost_usd:
                    return manifest

                t0 = time.monotonic()
                ws = rdir / "workspaces" / f"{case.case_id}_r{rep}"
                if case_runner is not None:
                    res = case_runner(case, rep, ws)
                else:
                    outcome = await run_task(
                        ws,
                        case.goal,
                        config,
                        provider=provider,
                        cache_dir=rdir / "replay_cache",
                        tmp_db_dir=rdir,
                    )
                    resolved = outcome.status == "completed"
                    res = CaseResult(
                        run_id=run_id,
                        case_id=case.case_id,
                        repeat_idx=rep,
                        resolved=resolved,
                        patch_applies=bool(outcome.patch_text),
                        empty_patch=not bool(outcome.patch_text),
                        cost_usd=outcome.cost_usd,
                        input_tokens=outcome.input_tokens,
                        output_tokens=outcome.output_tokens,
                        steps=outcome.steps,
                        wall_time_s=round(time.monotonic() - t0, 3),
                        error=outcome.error,
                        patch_text=outcome.patch_text,
                    )
                    (rdir / "trajectories" / f"{case.case_id}_r{rep}.json").write_text(
                        json.dumps(outcome.events, indent=2), encoding="utf-8"
                    )

                if res.failure_category is None and not res.resolved:
                    res.failure_category = classify_failure(res)

                total_cost += res.cost_usd
                with results_path.open("a", encoding="utf-8") as fh:
                    fh.write(res.model_dump_json() + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())

        return manifest

    def summarize_run(self, run_id: str) -> dict[str, Any]:
        rdir = self.run_dir(run_id)
        manifest = Manifest.model_validate_json(
            (rdir / "manifest.json").read_text(encoding="utf-8")
        )
        results_path = rdir / "results.jsonl"
        rows = (
            [
                CaseResult.model_validate_json(ln)
                for ln in results_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            if results_path.is_file()
            else []
        )
        n = len(rows)
        resolved = sum(1 for r in rows if r.resolved)
        rate, ci_lo, ci_hi = wilson_ci(resolved, n)
        total_cost = sum(r.cost_usd for r in rows)
        taxonomy: dict[str, int] = {}
        for r in rows:
            if r.failure_category:
                taxonomy[r.failure_category] = taxonomy.get(r.failure_category, 0) + 1

        return {
            "run_id": run_id,
            "suite": manifest.suite,
            "split": manifest.split,
            "n": n,
            "resolved": resolved,
            "resolved_rate": round(rate, 4),
            "ci_95": [round(ci_lo, 4), round(ci_hi, 4)],
            "total_cost_usd": round(total_cost, 4),
            "failure_taxonomy": taxonomy,
        }

    def generate_report(self, run_id: str) -> tuple[str, dict[str, Any]]:
        summary = self.summarize_run(run_id)
        rdir = self.run_dir(run_id)
        md = "\n".join(
            [
                f"# Evaluation Report: `{run_id}`",
                f"- Suite: `{summary['suite']}` ({summary['split']})",
                f"- Cases: {summary['resolved']} / {summary['n']} "
                f"({summary['resolved_rate'] * 100:.1f}%)",
                f"- 95% Wilson CI: [{summary['ci_95'][0] * 100:.1f}%, "
                f"{summary['ci_95'][1] * 100:.1f}%]",
                f"- Total Cost: ${summary['total_cost_usd']:.4f}",
                f"- Failure Taxonomy: {json.dumps(summary['failure_taxonomy'])}",
            ]
        )
        (rdir / "reports" / "report.md").write_text(md, encoding="utf-8")
        (rdir / "reports" / "report.json").write_text(
            json.dumps(summary, indent=2), encoding="utf-8"
        )
        return md, summary

    def compare_runs(self, run_a: str, run_b: str) -> dict[str, Any]:
        rows_a = {
            (r.case_id, r.repeat_idx): r
            for r in (
                CaseResult.model_validate_json(ln)
                for ln in (self.run_dir(run_a) / "results.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if ln.strip()
            )
        }
        rows_b = {
            (r.case_id, r.repeat_idx): r
            for r in (
                CaseResult.model_validate_json(ln)
                for ln in (self.run_dir(run_b) / "results.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if ln.strip()
            )
        }
        common = sorted(set(rows_a.keys()) & set(rows_b.keys()))
        b_only_a = sum(1 for k in common if rows_a[k].resolved and not rows_b[k].resolved)
        c_only_b = sum(1 for k in common if not rows_a[k].resolved and rows_b[k].resolved)
        deltas = [
            (1.0 if rows_b[k].resolved else 0.0) - (1.0 if rows_a[k].resolved else 0.0)
            for k in common
        ]
        p_val = exact_mcnemar_p(b_only_a, c_only_b)
        mean_d, ci_lo, ci_hi = paired_bootstrap_ci(deltas)
        return {
            "run_a": run_a,
            "run_b": run_b,
            "paired_n": len(common),
            "mean_delta": round(mean_d, 4),
            "delta_ci_95": [round(ci_lo, 4), round(ci_hi, 4)],
            "mcnemar_p": round(p_val, 6),
            "significant": p_val < 0.05,
        }
