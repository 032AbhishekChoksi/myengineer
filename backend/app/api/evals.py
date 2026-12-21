"""Admin-only, read-only evaluation dashboard API endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request

from app.authz.deps import require_permission
from app.authz.policy import Principal
from evals.runner import EvalRunner

router = APIRouter(prefix="/api/admin/evals", tags=["evals"])


def _runner(request: Request) -> EvalRunner:
    runs_dir: Path = request.app.state.settings.data_dir / "eval_runs"
    return EvalRunner(runs_dir)


@router.get("/runs")
async def list_eval_runs(
    request: Request,
    _principal: Principal = Depends(require_permission("admin.evals")),
) -> list[dict[str, Any]]:
    runner = _runner(request)
    out: list[dict[str, Any]] = []
    for p in sorted(runner.runs_dir.iterdir()):
        if p.is_dir() and (p / "manifest.json").is_file():
            out.append(runner.summarize_run(p.name))
    return out


@router.get("/compare")
async def compare_eval_runs(
    run_a: str,
    run_b: str,
    request: Request,
    _principal: Principal = Depends(require_permission("admin.evals")),
) -> dict[str, Any]:
    runner = _runner(request)
    return runner.compare_runs(run_a, run_b)
