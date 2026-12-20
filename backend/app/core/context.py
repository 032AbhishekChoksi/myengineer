"""Context assembly and token-budget enforcement for the agent loop."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.llm.types import ChatMessage, ContentPart, ToolCallPart, ToolResultMessage, ToolResultPart
from app.llm.usage import estimate_tokens
from app.sandbox.output_cap import truncate_text_head_tail

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
_SKIP_TREE_DIRS = frozenset(
    {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)


def render_system_prompt(
    *,
    workspace_path: str = "/workspace",
    os_info: str = "Linux (Debian bookworm sandbox)",
    runtime_info: str = "Python 3.11, Node.js 20 LTS, git, ripgrep",
) -> str:
    """Render the Jinja2 agent system prompt."""
    env = Environment(
        loader=FileSystemLoader(str(_PROMPTS_DIR)),
        autoescape=select_autoescape(enabled_extensions=()),
    )
    template = env.get_template("agent_system.j2")
    return template.render(
        workspace_path=workspace_path,
        os_info=os_info,
        runtime_info=runtime_info,
    ).strip()


def build_compact_tree(workspace_root: Path, *, max_depth: int = 2, max_entries: int = 60) -> str:
    """Build a compact depth-limited directory tree string for prompt context."""
    root = workspace_root.resolve()
    if not root.is_dir():
        return "(empty workspace)"

    lines: list[str] = []

    def _walk(cur: Path, prefix: str, depth: int) -> None:
        if depth > max_depth or len(lines) >= max_entries:
            return
        try:
            children = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for child in children:
            if child.name in _SKIP_TREE_DIRS:
                continue
            if len(lines) >= max_entries:
                lines.append(f"{prefix}... (truncated)")
                return
            is_dir = child.is_dir()
            lines.append(f"{prefix}{child.name}{'/' if is_dir else ''}")
            if is_dir and depth < max_depth:
                _walk(child, f"{prefix}  ", depth + 1)

    _walk(root, "", 1)
    return "\n".join(lines) if lines else "(empty workspace)"


def _message_tokens(msg: ChatMessage | ToolResultMessage, model: str) -> int:
    text = msg.text_content()
    if isinstance(msg, ChatMessage) and not isinstance(msg.content, str):
        for part in msg.content:
            if isinstance(part, ToolCallPart):
                text += f" {part.name} {part.arguments}"
    return estimate_tokens(text, model) + 8


def _truncate_message_tool_results(
    msg: ChatMessage | ToolResultMessage, max_chars: int
) -> ChatMessage | ToolResultMessage:
    if isinstance(msg, ToolResultMessage):
        if len(msg.content) <= max_chars:
            return msg
        clipped, _ = truncate_text_head_tail(msg.content, max_chars)
        return msg.model_copy(update={"content": clipped})

    if isinstance(msg.content, list):
        changed = False
        new_parts: list[ContentPart] = []
        for part in msg.content:
            if isinstance(part, ToolResultPart) and len(part.content) > max_chars:
                clipped, _ = truncate_text_head_tail(part.content, max_chars)
                new_parts.append(part.model_copy(update={"content": clipped}))
                changed = True
            else:
                new_parts.append(part)
        if changed:
            return msg.model_copy(update={"content": new_parts})
    return msg


def assemble_context(
    *,
    system_prompt: str,
    goal: str,
    workspace_tree: str,
    history_messages: Sequence[ChatMessage],
    task_messages: Sequence[ChatMessage | ToolResultMessage],
    context_window: int,
    model: str,
    reserve_output_tokens: int = 4096,
    keep_recent_messages: int = 6,
    max_tool_result_chars: int = 6000,
) -> list[ChatMessage | ToolResultMessage]:
    """Assemble prompt messages while respecting the model's context window.

    Priority order (never dropped):
    1. System prompt (+ workspace tree)
    2. Task goal message
    3. Most recent `keep_recent_messages` task turns

    If over budget:
    1. Truncate oversized tool results (head+tail).
    2. Drop oldest conversation history messages.
    3. Drop oldest intermediate task messages (before `keep_recent_messages`).
    """
    budget = max(1024, context_window - reserve_output_tokens)

    sys_msg = ChatMessage(
        role="system",
        content=f"{system_prompt}\n\n## Workspace Tree\n```\n{workspace_tree}\n```",
    )
    goal_msg = ChatMessage(role="user", content=f"Goal: {goal}")

    history = list(history_messages)
    working_task: list[ChatMessage | ToolResultMessage] = list(task_messages)

    def _total_tokens() -> int:
        return (
            _message_tokens(sys_msg, model)
            + _message_tokens(goal_msg, model)
            + sum(_message_tokens(m, model) for m in history)
            + sum(_message_tokens(m, model) for m in working_task)
        )

    if _total_tokens() <= budget:
        return [sys_msg, *history, goal_msg, *working_task]

    # Step 1: Truncate oversized tool results
    working_task = [_truncate_message_tool_results(m, max_tool_result_chars) for m in working_task]

    # Step 2: Drop oldest history messages
    while history and _total_tokens() > budget:
        history.pop(0)

    # Step 3: Drop oldest intermediate task messages while keeping the most recent N
    if len(working_task) > keep_recent_messages:
        head_drop_limit = len(working_task) - keep_recent_messages
        dropped = 0
        while dropped < head_drop_limit and _total_tokens() > budget:
            working_task.pop(0)
            dropped += 1

    # Step 4: If still over budget, aggressively truncate tool results in remaining messages
    if _total_tokens() > budget:
        working_task = [_truncate_message_tool_results(m, 1200) for m in working_task]

    return [sys_msg, *history, goal_msg, *working_task]
