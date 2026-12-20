"""Phase 4 plan-driven executor tools: complete_step, propose_plan_change, ask_user."""

from __future__ import annotations

from typing import cast

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolContext, ToolResult, ToolRisk


class CompleteStepArgs(BaseModel):
    summary: str = Field(description="Concise summary of what was completed in this step")
    evidence: str = Field(
        description="Concrete verification evidence (e.g. command exit code 0 or file check)"
    )


class CompleteStepTool(Tool):
    name = "complete_step"
    description = (
        "Mark the current plan step complete with a summary and concrete verification evidence. "
        "For implement/verify steps, you must have run a verification command or file check first."
    )
    args_model = CompleteStepArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(CompleteStepArgs, args)
        if ctx.requires_verification and not ctx.verified_actions:
            return ToolResult(
                content=(
                    "Cannot complete step yet: this step has acceptance criteria requiring "
                    "verification. Run a command (e.g. pytest / python script) or read/verify "
                    "the file first, then call complete_step with concrete evidence."
                ),
                is_error=True,
            )
        if not a.evidence.strip():
            return ToolResult(
                content="Evidence cannot be empty. Provide observed command output or file checks.",
                is_error=True,
            )
        return ToolResult(
            content=a.summary,
            metadata={"step_completed": True, "summary": a.summary, "evidence": a.evidence},
        )


class ProposePlanChangeArgs(BaseModel):
    reason: str = Field(description="Why the current plan needs adjustment")
    suggestion: str = Field(description="Suggested change to the remaining plan steps")


class ProposePlanChangeTool(Tool):
    name = "propose_plan_change"
    description = (
        "Request a plan revision when you discover an obstacle, missing dependency, or better "
        "approach. Does not mutate the plan directly."
    )
    args_model = ProposePlanChangeArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(ProposePlanChangeArgs, args)
        if ctx.on_propose_plan_change is not None:
            await ctx.on_propose_plan_change(a.reason, a.suggestion)
        return ToolResult(
            content=f"Plan change requested: {a.reason}",
            metadata={"plan_change_proposed": True, "reason": a.reason, "suggestion": a.suggestion},
        )


class AskUserArgs(BaseModel):
    question: str = Field(description="Clear question for the user")
    options: list[str] = Field(
        default_factory=list,
        description="Optional quick-reply choices for the user",
    )


class AskUserTool(Tool):
    name = "ask_user"
    description = "Pause execution to ask the user a clarifying question and wait for their answer."
    args_model = AskUserArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(AskUserArgs, args)
        if ctx.on_ask_user is None:
            return ToolResult(
                content="Interactive user clarification is not available in this mode.",
                is_error=True,
            )
        answer = await ctx.on_ask_user(a.question, a.options)
        return ToolResult(content=f"User answered: {answer}", metadata={"answer": answer})
