"""Router agent and deterministic intent/guardrail configuration."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from app.agents.base import Agent, AgentResult, TaskContext, render_prompt_template
from app.core.context import build_compact_tree
from app.llm.types import ChatMessage

IntentType = Literal[
    "build", "add_feature", "fix_bug", "run_or_test", "explain", "research", "chat"
]

_DEFAULT_INTENTS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "intents.yaml"

_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|yo|thanks|thank you|thx|ok|okay|good morning|good evening)[!.\s]*$",
    re.IGNORECASE,
)


class IntentPolicyConfig(BaseModel):
    """Per-intent tool allowlist and execution limits loaded from config/intents.yaml."""

    requires_plan: bool = True
    needs_research: bool = False
    max_steps: int = 40
    min_plan_steps: int = 2
    max_plan_steps: int = 12
    tools: list[str] = Field(default_factory=list)


class RouteDecision(BaseModel):
    """Structured routing decision returned by RouterAgent."""

    intent: IntentType
    confidence: float = Field(ge=0.0, le=1.0)
    needs_clarification: bool = False
    clarifying_question: str | None = None
    requires_plan: bool = True
    needs_research: bool = False
    tool_allowlist: list[str] = Field(default_factory=list)
    rationale: str = ""


def load_intent_configs(path: Path | None = None) -> dict[str, IntentPolicyConfig]:
    """Load intent-to-tools and limits mapping from config/intents.yaml."""
    cfg_path = path or _DEFAULT_INTENTS_PATH
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    out: dict[str, IntentPolicyConfig] = {}
    for name, data in (raw.get("intents") or {}).items():
        out[str(name)] = IntentPolicyConfig.model_validate(data or {})
    return out


def is_workspace_empty(workspace_root: Path) -> bool:
    """Return True if workspace_root has no user files (ignoring .git and .gitignore)."""
    if not workspace_root.is_dir():
        return True
    for child in workspace_root.iterdir():
        if child.name in (".git", ".gitignore"):
            continue
        return False
    return True


class RouterAgent(Agent[RouteDecision]):
    """Classifies user messages with deterministic guardrails and config-driven tools."""

    name = "router"
    role = "fast"
    prompt_template = "router.j2"
    output_model = RouteDecision
    temperature = 0.0

    def __init__(
        self,
        *,
        confidence_threshold: float = 0.55,
        intents_path: Path | None = None,
    ) -> None:
        self._confidence_threshold = confidence_threshold
        self._intents = load_intent_configs(intents_path)

    def get_intent_config(self, intent: str) -> IntentPolicyConfig:
        """Return configured policy for an intent."""
        return self._intents.get(intent, IntentPolicyConfig())

    def build_messages(self, ctx: TaskContext) -> tuple[list[ChatMessage], str]:
        is_empty = is_workspace_empty(ctx.workspace_root)
        tree = "(empty)" if is_empty else build_compact_tree(ctx.workspace_root, max_depth=1)
        sys_prompt, version = render_prompt_template(
            self.prompt_template,
            is_empty=is_empty,
            workspace_tree=tree,
            prior_task_goal=ctx.prior_task_goal,
            prior_task_status=ctx.prior_task_status,
            prior_task_summary=ctx.prior_task_summary,
        )
        msgs: list[ChatMessage] = [ChatMessage(role="system", content=sys_prompt)]
        for hist in ctx.history_messages[-6:]:
            msgs.append(hist)
        msgs.append(ChatMessage(role="user", content=ctx.goal))
        return msgs, version

    def apply_guardrails(
        self,
        decision: RouteDecision,
        *,
        workspace_root: Path,
        forced_intent: IntentType | None = None,
    ) -> RouteDecision:
        """Apply deterministic guardrails and resolve tool_allowlist from config."""
        intent = forced_intent or decision.intent
        is_empty = is_workspace_empty(workspace_root)
        needs_clarification = decision.needs_clarification
        clarifying_question = decision.clarifying_question
        rationale = decision.rationale

        if forced_intent is None:
            if decision.confidence < self._confidence_threshold and not needs_clarification:
                needs_clarification = True
                clarifying_question = clarifying_question or (
                    "Could you clarify what you would like me to do (e.g. build, fix, or explain)?"
                )
            if is_empty and intent in ("fix_bug", "add_feature"):
                intent = "build"
                rationale = f"{rationale} (Workspace is empty; treating as a new build.)".strip()

        cfg = self.get_intent_config(intent)
        return decision.model_copy(
            update={
                "intent": intent,
                "needs_clarification": needs_clarification,
                "clarifying_question": clarifying_question,
                "requires_plan": cfg.requires_plan,
                "needs_research": decision.needs_research or cfg.needs_research,
                "tool_allowlist": list(cfg.tools),
                "rationale": rationale,
            }
        )

    async def route(
        self,
        ctx: TaskContext,
        *,
        forced_intent: IntentType | None = None,
    ) -> AgentResult[RouteDecision]:
        """Route a user message, short-circuiting greetings without an LLM call."""
        if forced_intent is None and _GREETING_RE.match(ctx.goal):
            cfg = self.get_intent_config("chat")
            return AgentResult(
                output=RouteDecision(
                    intent="chat",
                    confidence=1.0,
                    needs_clarification=False,
                    requires_plan=cfg.requires_plan,
                    needs_research=cfg.needs_research,
                    tool_allowlist=list(cfg.tools),
                    rationale="Short greeting or acknowledgment.",
                ),
                prompt_version="1.0",
            )

        if forced_intent is not None:
            cfg = self.get_intent_config(forced_intent)
            return AgentResult(
                output=RouteDecision(
                    intent=forced_intent,
                    confidence=1.0,
                    needs_clarification=False,
                    requires_plan=cfg.requires_plan,
                    needs_research=cfg.needs_research,
                    tool_allowlist=list(cfg.tools),
                    rationale=f"Intent explicitly set to '{forced_intent}'.",
                ),
                prompt_version="1.0",
            )

        res = await self.run(ctx)
        guarded = self.apply_guardrails(
            res.output, workspace_root=ctx.workspace_root, forced_intent=forced_intent
        )
        return AgentResult(
            output=guarded,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            cost_usd=res.cost_usd,
            prompt_version=res.prompt_version,
            model=res.model,
        )
