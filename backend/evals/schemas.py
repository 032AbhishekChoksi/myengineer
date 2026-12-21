"""Typed schemas for the reproducible evaluation harness."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

SplitName = Literal["dev", "held_out"]
ReplayMode = Literal["passthrough", "record", "replay"]
FailureCategory = Literal[
    "no_patch",
    "patch_not_applicable",
    "wrong_localization",
    "incomplete_fix",
    "regression",
    "env_failure",
    "timeout_or_budget",
    "agent_crash",
    "format_error",
    "harness_error",
]


class Case(BaseModel):
    """A single benchmark case."""

    case_id: str
    suite: str
    split: SplitName = "dev"
    repo: str = ""
    base_commit: str = ""
    goal: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvalPolicy(BaseModel):
    """Declared, versioned eval-mode approval and network policy."""

    version: str = "1.0"
    auto_approve_sandbox: bool = True
    deny_network: bool = True
    deny_push_and_deploy: bool = True
    deny_secrets: bool = True


class RunConfig(BaseModel):
    """Feature flags and budget configuration for an evaluation run."""

    suite: str
    split: SplitName = "dev"
    model: str = "fake/fake-coding"
    max_cost_usd: float = Field(default=5.0, gt=0.0)
    per_case_timeout_s: int = Field(default=120, ge=1)
    repeats: int = Field(default=1, ge=1, le=10)
    replay_mode: ReplayMode = "passthrough"
    router_enabled: bool = True
    planner_enabled: bool = True
    debug_loop_enabled: bool = True
    context_engine_enabled: bool = True
    self_review_enabled: bool = False
    research_enabled: bool = False
    eval_policy: EvalPolicy = Field(default_factory=EvalPolicy)


class Manifest(BaseModel):
    """Reproducibility manifest recorded for every evaluation run."""

    run_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    git_sha: str = "unknown"
    git_dirty: bool = False
    suite: str
    split: SplitName
    config: RunConfig
    config_hash: str
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    python_version: str = ""


class CaseResult(BaseModel):
    """Outcome of executing and scoring one Case (persisted to results.jsonl)."""

    run_id: str
    case_id: str
    repeat_idx: int = 0
    resolved: bool = False
    patch_applies: bool = False
    empty_patch: bool = True
    f2p_passed: int = 0
    f2p_total: int = 0
    p2p_passed: int = 0
    p2p_total: int = 0
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    steps: int = 0
    wall_time_s: float = 0.0
    integrity_flags: int = 0
    failure_category: FailureCategory | None = None
    error: str | None = None
    patch_text: str = ""


class TaskOutcome(BaseModel):
    """Outcome returned by the headless `run_task` entrypoint."""

    status: str
    summary: str = ""
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    steps: int = 0
    patch_text: str = ""
    events: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
