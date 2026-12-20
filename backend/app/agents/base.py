"""Uniform stateless Agent[TOut] abstraction with structured output and event emission."""

from __future__ import annotations

import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar

import structlog
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel

from app.core.events import AgentFinishedEvent, AgentStartedEvent, EventBus
from app.errors import AppError
from app.llm.gateway import LLMGateway
from app.llm.types import ChatMessage, LLMError, LLMRequest, LLMRequestMetadata

TOut = TypeVar("TOut", bound=BaseModel)

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
_VERSION_RE = re.compile(r"PROMPT_VERSION:\s*([0-9A-Za-z._-]+)")
logger = structlog.get_logger("app.agents")


class AgentOutputError(AppError):
    """Raised when an agent fails to produce valid structured output after retry."""

    def __init__(self, message: str, *, agent_name: str) -> None:
        super().__init__(code="agent_output_error", message=message, status_code=422)
        self.agent_name = agent_name


@dataclass
class TaskContext:
    """Stateless execution context passed into every Agent.run()."""

    task_id: uuid.UUID
    project_id: uuid.UUID
    goal: str
    workspace_root: Path
    gateway: LLMGateway
    event_bus: EventBus
    model_override: str | None = None
    history_messages: list[ChatMessage] = field(default_factory=list)
    prior_task_summary: str | None = None
    prior_task_goal: str | None = None
    prior_task_status: str | None = None
    project_brief: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResult(Generic[TOut]):
    """Structured output and accounting returned by an Agent invocation."""

    output: TOut
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    prompt_version: str = "1.0"
    model: str = ""


def render_prompt_template(template_name: str, **context: Any) -> tuple[str, str]:
    """Render a Jinja2 prompt under app/prompts/ and extract its PROMPT_VERSION."""
    env = Environment(
        loader=FileSystemLoader(str(_PROMPTS_DIR)),
        autoescape=select_autoescape(enabled_extensions=()),
    )
    raw_source = (_PROMPTS_DIR / template_name).read_text(encoding="utf-8")
    match = _VERSION_RE.search(raw_source)
    prompt_version = match.group(1) if match else "1.0"
    rendered = env.get_template(template_name).render(**context).strip()
    return rendered, prompt_version


class Agent(ABC, Generic[TOut]):
    """Base class for stateless, schema-validated agents."""

    name: str
    role: str
    prompt_template: str
    output_model: type[TOut]
    temperature: float = 0.0

    @abstractmethod
    def build_messages(self, ctx: TaskContext) -> tuple[list[ChatMessage], str]:
        """Build the LLM messages and return (messages, prompt_version)."""
        ...

    async def run(self, ctx: TaskContext) -> AgentResult[TOut]:
        """Execute the agent using the gateway's structured-output path."""
        log = logger.bind(
            agent=self.name,
            task_id=str(ctx.task_id),
            project_id=str(ctx.project_id),
        )
        messages, prompt_version = self.build_messages(ctx)
        await ctx.event_bus.emit(
            ctx.task_id,
            AgentStartedEvent(
                agent=self.name,
                role=self.role,
                prompt_version=prompt_version,
            ),
        )

        req = LLMRequest(
            model=ctx.model_override or "",
            messages=messages,
            temperature=self.temperature,
            response_schema=self.output_model,
            metadata=LLMRequestMetadata(project_id=ctx.project_id, purpose=self.name),
        )
        try:
            resp = await ctx.gateway.complete(
                req,
                role=None if ctx.model_override else self.role,
            )
            parsed = self.output_model.model_validate_json(resp.text)
        except LLMError as exc:
            log.warning("agent_llm_error", error_code=exc.code)
            await ctx.event_bus.emit(
                ctx.task_id,
                AgentFinishedEvent(
                    agent=self.name,
                    prompt_version=prompt_version,
                    success=False,
                    error=exc.message,
                ),
            )
            raise AgentOutputError(exc.message, agent_name=self.name) from exc
        except Exception as exc:
            log.warning("agent_output_validation_failed", error=str(exc))
            await ctx.event_bus.emit(
                ctx.task_id,
                AgentFinishedEvent(
                    agent=self.name,
                    prompt_version=prompt_version,
                    success=False,
                    error=str(exc),
                ),
            )
            raise AgentOutputError(
                f"Agent '{self.name}' failed to produce valid output: {exc}",
                agent_name=self.name,
            ) from exc

        cost = float(resp.usage.cost_usd or 0.0)
        await ctx.event_bus.emit(
            ctx.task_id,
            AgentFinishedEvent(
                agent=self.name,
                prompt_version=prompt_version,
                input_tokens=resp.usage.input_tokens,
                output_tokens=resp.usage.output_tokens,
                cost_usd=cost,
                success=True,
            ),
        )
        return AgentResult(
            output=parsed,
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            cost_usd=cost,
            prompt_version=prompt_version,
            model=resp.model,
        )
