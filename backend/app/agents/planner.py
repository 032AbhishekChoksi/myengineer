"""Planner agent, repo map builder, and pure plan validator."""

from __future__ import annotations

import ast
import re
from collections import deque
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.agents.base import (
    Agent,
    AgentOutputError,
    AgentResult,
    TaskContext,
    render_prompt_template,
)
from app.agents.router import IntentType
from app.llm.types import ChatMessage

PlanStepKind = Literal["research", "implement", "verify", "explain"]
PlanStepComplexity = Literal["low", "medium", "high"]
PlanStepStatus = Literal["pending", "in_progress", "done", "failed", "skipped", "blocked"]

_SKIP_DIRS = frozenset(
    {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", "dist"}
)
_JS_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|const|interface|type)\s+([A-Za-z_][A-Za-z0-9_]*)"
)


class PlanStep(BaseModel):
    """Single step in an execution plan."""

    id: str
    title: str
    description: str
    kind: PlanStepKind
    acceptance_criteria: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    complexity: PlanStepComplexity = "medium"
    status: PlanStepStatus = "pending"


class Plan(BaseModel):
    """Structured execution plan produced by PlannerAgent."""

    goal: str
    assumptions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=list)
    tech_choices: dict[str, str] = Field(default_factory=dict)


def validate_plan(
    plan: Plan,
    *,
    intent: str = "build",
    min_steps: int = 1,
    max_steps: int = 12,
) -> list[str]:
    """Pure validator checking step IDs, DAG acyclicity, bounds, and acceptance criteria."""
    errors: list[str] = []

    if not plan.steps:
        errors.append("Plan must contain at least one step.")
        return errors

    if len(plan.steps) < min_steps or len(plan.steps) > max_steps:
        errors.append(
            f"Plan step count ({len(plan.steps)}) must be between {min_steps} and {max_steps}."
        )

    seen_ids: set[str] = set()
    step_map: dict[str, PlanStep] = {}
    for step in plan.steps:
        sid = step.id.strip()
        if not sid:
            errors.append("Every step must have a non-empty id.")
            continue
        if sid in seen_ids:
            errors.append(f"Duplicate step id '{sid}'.")
            continue
        seen_ids.add(sid)
        step_map[sid] = step

    # Check dangling dependencies and self-loops
    in_degree: dict[str, int] = {sid: 0 for sid in step_map}
    adj: dict[str, list[str]] = {sid: [] for sid in step_map}
    for step in plan.steps:
        sid = step.id.strip()
        if sid not in step_map:
            continue
        for dep in step.depends_on:
            if dep == sid:
                errors.append(f"Step '{sid}' cannot depend on itself.")
            elif dep not in step_map:
                errors.append(f"Step '{sid}' has dangling depends_on '{dep}'.")
            else:
                adj[dep].append(sid)
                in_degree[sid] += 1

    # Topological cycle check (Kahn's algorithm)
    q = deque([sid for sid, deg in in_degree.items() if deg == 0])
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                q.append(nxt)
    if visited < len(step_map):
        errors.append("Plan dependencies contain a cycle.")

    # Acceptance criteria & verify step checks
    for step in plan.steps:
        if step.kind == "implement" and not [c for c in step.acceptance_criteria if c.strip()]:
            errors.append(
                f"Implement step '{step.id}' must define at least one acceptance criterion."
            )

    if intent in ("build", "add_feature") and not any(s.kind == "verify" for s in plan.steps):
        errors.append(f"Intent '{intent}' requires at least one 'verify' step.")

    return errors


def topological_order(steps: list[PlanStep]) -> list[PlanStep]:
    """Return steps ordered respecting depends_on (preserving input order for ties)."""
    by_id = {s.id: s for s in steps}
    in_deg = {s.id: len([d for d in s.depends_on if d in by_id]) for s in steps}
    ready = [s for s in steps if in_deg[s.id] == 0]
    ordered: list[PlanStep] = []
    while ready:
        cur = ready.pop(0)
        ordered.append(cur)
        for cand in steps:
            if cur.id in cand.depends_on and cand not in ordered and cand not in ready:
                in_deg[cand.id] -= 1
                if in_deg[cand.id] == 0:
                    ready.append(cand)
    return ordered


def build_repo_map(workspace_root: Path, *, max_files: int = 80) -> str:
    """Build a compact workspace file tree with top-level Python/TS/JS symbols."""
    root = workspace_root.resolve()
    if not root.is_dir():
        return "(empty workspace)"

    lines: list[str] = []
    for path in sorted(root.rglob("*")):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if len(lines) >= max_files:
            lines.append("... (truncated)")
            break
        rel = path.relative_to(root).as_posix()
        symbols: list[str] = []
        if path.suffix == ".py":
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        symbols.append(node.name)
            except SyntaxError:
                pass
        elif path.suffix in (".ts", ".tsx", ".js", ".jsx"):
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines()[:200]:
                m = _JS_SYMBOL_RE.match(line)
                if m:
                    symbols.append(m.group(1))
        if symbols:
            lines.append(f"{rel} [{', '.join(symbols[:10])}]")
        else:
            lines.append(rel)

    return "\n".join(lines) if lines else "(empty workspace)"


class PlannerAgent(Agent[Plan]):
    """Generates and revises validated execution plans."""

    name = "planner"
    role = "reasoning"
    prompt_template = "planner.j2"
    output_model = Plan
    temperature = 0.1

    def build_messages(self, ctx: TaskContext) -> tuple[list[ChatMessage], str]:
        intent: str = str(ctx.extra.get("intent", "build"))
        min_steps = int(ctx.extra.get("min_steps", 2))
        max_steps = int(ctx.extra.get("max_steps", 12))
        repo_map = build_repo_map(ctx.workspace_root)
        sys_prompt, version = render_prompt_template(
            self.prompt_template,
            intent=intent,
            min_steps=min_steps,
            max_steps=max_steps,
            project_brief=ctx.project_brief,
            prior_task_goal=ctx.prior_task_goal,
            prior_task_status=ctx.prior_task_status,
            prior_task_summary=ctx.prior_task_summary,
            repo_map=repo_map,
            validation_errors=ctx.extra.get("validation_errors"),
            revise_context=ctx.extra.get("revise_context"),
        )
        return [
            ChatMessage(role="system", content=sys_prompt),
            ChatMessage(role="user", content=f"Goal: {ctx.goal}"),
        ], version

    async def plan_with_validation(
        self,
        ctx: TaskContext,
        *,
        intent: IntentType,
        min_steps: int,
        max_steps: int,
    ) -> AgentResult[Plan]:
        """Generate a plan and retry once with specific validation errors if invalid."""
        ctx.extra["intent"] = intent
        ctx.extra["min_steps"] = min_steps
        ctx.extra["max_steps"] = max_steps
        ctx.extra.pop("validation_errors", None)

        total_in = 0
        total_out = 0
        total_cost = 0.0

        for attempt in range(2):
            res = await self.run(ctx)
            total_in += res.input_tokens
            total_out += res.output_tokens
            total_cost += res.cost_usd

            errors = validate_plan(
                res.output,
                intent=intent,
                min_steps=min_steps,
                max_steps=max_steps,
            )
            if not errors:
                return AgentResult(
                    output=res.output,
                    input_tokens=total_in,
                    output_tokens=total_out,
                    cost_usd=total_cost,
                    prompt_version=res.prompt_version,
                    model=res.model,
                )
            if attempt == 1:
                raise AgentOutputError(
                    f"Plan validation failed after retry: {'; '.join(errors)}",
                    agent_name=self.name,
                )
            ctx.extra["validation_errors"] = errors

        raise AgentOutputError("Plan validation failed", agent_name=self.name)

    async def revise(
        self,
        ctx: TaskContext,
        *,
        plan: Plan,
        trigger: str,
        evidence: str,
        intent: IntentType,
        min_steps: int,
        max_steps: int,
    ) -> AgentResult[Plan]:
        """Revise a plan after step failure or replan request, preserving completed steps."""
        completed = {s.id: s for s in plan.steps if s.status == "done"}
        ctx.extra["revise_context"] = {
            "trigger": trigger,
            "evidence": evidence,
            "previous_plan_json": plan.model_dump_json(indent=2),
        }
        try:
            res = await self.plan_with_validation(
                ctx, intent=intent, min_steps=min_steps, max_steps=max_steps
            )
        finally:
            ctx.extra.pop("revise_context", None)

        # Enforce verbatim preservation of completed steps
        merged_steps: list[PlanStep] = []
        seen: set[str] = set()
        for step in res.output.steps:
            if step.id in completed:
                merged_steps.append(completed[step.id])
            else:
                merged_steps.append(step)
            seen.add(step.id)
        for sid, comp_step in completed.items():
            if sid not in seen:
                merged_steps.insert(0, comp_step)

        res.output = res.output.model_copy(update={"steps": merged_steps})
        return res
