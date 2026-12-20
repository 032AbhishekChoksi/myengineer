"""Abstract Tool base class, ToolContext, and ToolResult."""

from __future__ import annotations

import asyncio
import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.llm.types import ToolSpec
from app.sandbox.base import Sandbox, Stream
from app.sandbox.policies import CommandPolicy

ToolRisk = Literal["safe", "write", "dangerous"]


class FileChangeRecord(BaseModel):
    """Structured diff record produced by file-mutating tools."""

    path: str
    kind: Literal["create", "modify", "delete"]
    diff_text: str = ""


class ToolResult(BaseModel):
    """Model-facing result returned by executing a Tool."""

    content: str
    is_error: bool = False
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


@dataclass
class ToolContext:
    """Isolated execution context passed to tools (no secrets, DB handles, or LLM gateway)."""

    sandbox: Sandbox
    workspace_root: Path
    task_id: uuid.UUID
    step: int = 0
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    policy: CommandPolicy = field(default_factory=CommandPolicy)
    emit_output: Callable[[Stream, bytes], Awaitable[None]] | None = None
    on_file_change: Callable[[FileChangeRecord], Awaitable[None]] | None = None
    # Phase 4 plan-driven callbacks & verification state (no DB handles or secrets)
    requires_verification: bool = False
    verified_actions: list[str] = field(default_factory=list)
    on_ask_user: Callable[[str, list[str]], Awaitable[str]] | None = None
    on_propose_plan_change: Callable[[str, str], Awaitable[None]] | None = None
    research_runner: Callable[[str, str], Awaitable[str]] | None = None
    web_tools_handler: Any = None
    # Phase 6 process manager & diagnosis callback
    process_manager: Any = None
    on_submit_diagnosis: Callable[[dict[str, Any]], Awaitable[str | None]] | None = None
    failed_patch_hashes: set[str] = field(default_factory=set)
    # Phase 7 context engine callbacks & stores
    index_store: Any = None
    recall_store: dict[str, str] = field(default_factory=dict)
    on_pin_context: Callable[[str, int | None, int | None], Awaitable[None]] | None = None
    on_remember: Callable[[str, str], Awaitable[str | None]] | None = None


class Tool(ABC):
    """Base class for all agent tools."""

    name: str
    description: str
    args_model: type[BaseModel]
    risk: ToolRisk

    def to_spec(self) -> ToolSpec:
        """Export this tool as a provider-agnostic ToolSpec."""
        return ToolSpec(
            name=self.name,
            description=self.description,
            parameters_json_schema=self.args_model.model_json_schema(),
        )

    @abstractmethod
    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Execute the tool with validated arguments."""
        ...
