"""Shared helpers for normalizing tool specs, tool calls, and tool choice across providers."""

from __future__ import annotations

import json
from typing import Any

from app.llm.types import ToolCall, ToolChoice, ToolChoiceName


def parse_tool_arguments(
    raw: str | dict[str, Any] | None,
) -> tuple[dict[str, Any], str | None, str | None]:
    """Parse raw tool arguments safely without raising on malformed JSON."""
    if raw is None:
        return {}, None, None
    if isinstance(raw, dict):
        return raw, None, None
    stripped = raw.strip()
    if not stripped:
        return {}, raw, None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return {}, raw, f"Invalid JSON arguments: {exc}"
    if not isinstance(parsed, dict):
        return {}, raw, "Tool arguments must be a JSON object"
    return parsed, raw, None


def build_tool_call(
    *,
    call_id: str,
    name: str,
    raw_arguments: str | dict[str, Any] | None,
) -> ToolCall:
    """Construct a ToolCall, capturing any JSON parse error instead of crashing."""
    args, raw_str, parse_err = parse_tool_arguments(raw_arguments)
    return ToolCall(
        id=call_id,
        name=name,
        arguments=args,
        raw_arguments=raw_str,
        parse_error=parse_err,
    )


def extract_tool_choice_name(choice: ToolChoice | None) -> str | None:
    """Return the explicit tool name if tool_choice targets a specific tool."""
    if isinstance(choice, ToolChoiceName):
        return choice.name
    if isinstance(choice, dict):
        return choice.get("name")
    return None
