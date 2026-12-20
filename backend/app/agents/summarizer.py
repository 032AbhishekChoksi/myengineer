"""Summarizer agent producing final user summary and rolling ProjectBrief."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.agents.base import Agent, TaskContext, render_prompt_template
from app.llm.types import ChatMessage


class SummaryOutput(BaseModel):
    """Structured output from SummarizerAgent."""

    final_summary: str = Field(
        description="User-facing summary of changes, how to run, and caveats"
    )
    project_brief: str = Field(description="Updated concise ProjectBrief under 300 words")


class SummarizerAgent(Agent[SummaryOutput]):
    """Generates final task summary and updates the rolling ProjectBrief."""

    name = "summarizer"
    role = "fast"
    prompt_template = "summarizer.j2"
    output_model = SummaryOutput
    temperature = 0.1

    def build_messages(self, ctx: TaskContext) -> tuple[list[ChatMessage], str]:
        sys_prompt, version = render_prompt_template(self.prompt_template)
        step_summaries = ctx.extra.get("step_summaries") or []
        changed_files = ctx.extra.get("changed_files") or []
        research_block = ctx.extra.get("research_block") or ""
        user_body = (
            f"Goal: {ctx.goal}\n\n"
            f"Previous ProjectBrief:\n{ctx.project_brief or '(none)'}\n\n"
            f"Completed Steps:\n{chr(10).join(f'- {s}' for s in step_summaries) or '(none)'}\n\n"
            f"Changed Files:\n{chr(10).join(f'- {f}' for f in changed_files) or '(none)'}\n\n"
            f"{research_block}"
        ).strip()
        return [
            ChatMessage(role="system", content=sys_prompt),
            ChatMessage(role="user", content=user_body),
        ], version
