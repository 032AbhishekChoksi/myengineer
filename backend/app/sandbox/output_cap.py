"""Output byte-capping utility keeping head and tail with a truncation marker."""

from __future__ import annotations


def truncate_head_tail(data: bytes, max_bytes: int) -> tuple[bytes, bool]:
    """Cap data to at most max_bytes, keeping head and tail if truncated."""
    if max_bytes <= 0 or len(data) <= max_bytes:
        return data, False

    omitted = len(data) - max_bytes
    marker = f"\n... [output truncated: {omitted} bytes omitted] ...\n".encode()
    if max_bytes <= len(marker) + 16:
        return data[:max_bytes], True

    keep = max_bytes - len(marker)
    head_len = keep // 2
    tail_len = keep - head_len
    return data[:head_len] + marker + data[-tail_len:], True


def truncate_text_head_tail(text: str, max_chars: int) -> tuple[str, bool]:
    """Cap text to at most max_chars, keeping head and tail if truncated."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text, False

    omitted = len(text) - max_chars
    marker = f"\n... [truncated: {omitted} chars omitted] ...\n"
    if max_chars <= len(marker) + 16:
        return text[:max_chars], True

    keep = max_chars - len(marker)
    head_len = keep // 2
    tail_len = keep - head_len
    return text[:head_len] + marker + text[-tail_len:], True
