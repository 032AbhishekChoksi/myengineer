"""Advisory SelfReviewAgent (fast role, tool-less) for final diff review."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.agents.base import Agent, TaskContext, render_prompt_template
from app.llm.types import ChatMessage


class SelfReviewOutput(BaseModel):
    """Structured advisory findings from reviewing the final task diff."""

    approved: bool = True
    findings: list[str] = Field(default_factory=list)


class SelfReviewAgent(Agent[SelfReviewOutput]):
    name = "self_review"
    role = "fast"
    prompt_template = "self_review.j2"
    output_model = SelfReviewOutput
    temperature = 0.1

    def build_messages(self, ctx: TaskContext) -> tuple[list[ChatMessage], str]:
        diff_text = str(ctx.extra.get("diff_text", ""))[:8000]
        sys_prompt, version = render_prompt_template(
            self.prompt_template,
            goal=ctx.goal,
            diff_text=diff_text,
        )
        return [
            ChatMessage(role="system", content=sys_prompt),
            ChatMessage(role="user", content="Review the diff above and return JSON."),
        ], version
