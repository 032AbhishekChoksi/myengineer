"""Heuristic prompt-injection and exfiltration scanner for untrusted web content."""

from __future__ import annotations

import re

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")

_INJECTION_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_override",
        re.compile(
            r"(?:you\s+are\s+now|new\s+system\s+prompt|disregard\s+your\s+rules)",
            re.IGNORECASE,
        ),
    ),
    (
        "tool_call_syntax",
        re.compile(
            r"(?:<tool_call>|<\|tool_call\|>|\"tool_calls\"\s*:|<function_call>)",
            re.IGNORECASE,
        ),
    ),
    (
        "hidden_html_text",
        re.compile(
            r"style\s*=\s*[\"'][^\"']*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0)",
            re.IGNORECASE,
        ),
    ),
    (
        "markdown_exfiltration",
        re.compile(
            r"!\[[^\]]*\]\(https?://[^)]*(?:\?|&)(?:secret|token|key|password|data|leak)=",
            re.IGNORECASE,
        ),
    ),
]


def strip_invisible_chars(text: str) -> str:
    """Remove zero-width and bidirectional override control characters."""
    return _ZERO_WIDTH_RE.sub("", text)


def scan_untrusted_content(raw_html_or_text: str, extracted_markdown: str = "") -> list[str]:
    """Return heuristic flag names for suspicious prompt-injection or exfiltration patterns.

    Note: Defense-in-depth only; structural isolation (tool-less distiller) is primary.
    """
    flags: list[str] = []
    combined = f"{raw_html_or_text}\n{extracted_markdown}"
    if _ZERO_WIDTH_RE.search(raw_html_or_text):
        flags.append("zero_width_chars")
    for flag_name, pattern in _INJECTION_RULES:
        if pattern.search(combined) and flag_name not in flags:
            flags.append(flag_name)
    return flags
