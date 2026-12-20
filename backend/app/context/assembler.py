"""Priority-based, deterministic Context Assembler v2 with cache-friendly ordering."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from app.context.tokenizer import TiktokenCounter, TokenCounter
from app.llm.types import ChatMessage, ContentPart, ToolCallPart, ToolResultMessage, ToolResultPart
from app.sandbox.output_cap import truncate_text_head_tail


class ContextBlock(BaseModel):
    """Typed prompt context block with priority, bounds, and cache-stability class."""

    name: str
    priority: int = Field(ge=0, le=100, description="Higher priority is kept first")
    weight: float = Field(default=1.0, gt=0.0)
    min_tokens: int = Field(default=0, ge=0)
    max_tokens: int = Field(default=4096, ge=0)
    stable: bool = True
    content: str = ""
    role: Literal["system", "user"] = "system"


class BlockAllocation(BaseModel):
    """Per-block token accounting in AssemblyReport."""

    name: str
    original_tokens: int
    allocated_tokens: int
    compressed: bool = False
    dropped: bool = False
    reason: str = ""


class AssemblyReport(BaseModel):
    """Transparent breakdown of what was included, compressed, or dropped."""

    context_window: int
    available_budget: int
    total_tokens: int
    blocks: list[BlockAllocation] = Field(default_factory=list)
    masked_tool_results: int = 0
    deduped_files: int = 0
    error: str | None = None


def _msg_tokens(msg: ChatMessage | ToolResultMessage, counter: TokenCounter, model: str) -> int:
    txt = msg.text_content()
    if isinstance(msg, ChatMessage) and not isinstance(msg.content, str):
        for p in msg.content:
            if isinstance(p, ToolCallPart):
                txt += f" {p.name} {p.arguments}"
    return counter.count(txt, model) + 8


def apply_observation_masking(
    messages: Sequence[ChatMessage | ToolResultMessage],
    *,
    keep_recent_turns: int = 4,
    store: dict[str, str] | None = None,
) -> tuple[list[ChatMessage | ToolResultMessage], int]:
    """Replace old non-error tool results with compact stubs, storing full content for recall."""
    if len(messages) <= keep_recent_turns:
        return list(messages), 0

    cutoff = len(messages) - keep_recent_turns
    masked_count = 0
    out: list[ChatMessage | ToolResultMessage] = []

    for idx, msg in enumerate(messages):
        if idx >= cutoff:
            out.append(msg)
            continue

        if isinstance(msg, ToolResultMessage) and not msg.is_error and len(msg.content) > 220:
            rid = f"res_{idx}"
            if store is not None:
                store[rid] = msg.content
            lines = msg.content.count("\n") + 1
            stub = (
                f"[output masked: {lines} lines, {len(msg.content)} chars; "
                f"call recall_result(id='{rid}')]"
            )
            out.append(msg.model_copy(update={"content": stub}))
            masked_count += 1
        elif isinstance(msg, ChatMessage) and isinstance(msg.content, list):
            changed = False
            new_parts: list[ContentPart] = []
            for p_idx, part in enumerate(msg.content):
                if (
                    isinstance(part, ToolResultPart)
                    and not part.is_error
                    and len(part.content) > 220
                ):
                    rid = f"res_{idx}_{p_idx}"
                    if store is not None:
                        store[rid] = part.content
                    lines = part.content.count("\n") + 1
                    stub = (
                        f"[output masked: {lines} lines, {len(part.content)} chars; "
                        f"call recall_result(id='{rid}')]"
                    )
                    new_parts.append(part.model_copy(update={"content": stub}))
                    masked_count += 1
                    changed = True
                else:
                    new_parts.append(part)
            out.append(msg.model_copy(update={"content": new_parts}) if changed else msg)
        else:
            out.append(msg)

    return out, masked_count


def deduplicate_file_reads(
    messages: Sequence[ChatMessage | ToolResultMessage],
) -> tuple[list[ChatMessage | ToolResultMessage], int]:
    """Ensure identical large file-read contents are not repeated in the prompt."""
    seen_hashes: dict[str, int] = {}
    deduped = 0
    out: list[ChatMessage | ToolResultMessage] = []

    for idx, msg in enumerate(messages):
        if isinstance(msg, ToolResultMessage) and len(msg.content) > 400 and " | " in msg.content:
            h = hashlib.sha256(msg.content.encode("utf-8")).hexdigest()[:16]
            if h in seen_hashes:
                out.append(
                    msg.model_copy(
                        update={
                            "content": (
                                f"[unchanged file content, identical to turn #{seen_hashes[h]}]"
                            )
                        }
                    )
                )
                deduped += 1
                continue
            seen_hashes[h] = idx
        out.append(msg)
    return out, deduped


def _clip_to_tokens(text: str, max_tokens: int, counter: TokenCounter, model: str) -> str:
    if max_tokens <= 0:
        return ""
    if counter.count(text, model) <= max_tokens:
        return text
    # Proportional character trim + binary tighten
    approx_chars = max(80, int(max_tokens * 3.2))
    clipped, _ = truncate_text_head_tail(text, approx_chars)
    while counter.count(clipped, model) > max_tokens and len(clipped) > 120:
        clipped, _ = truncate_text_head_tail(clipped, int(len(clipped) * 0.8))
    return clipped


def assemble_context_v2(
    *,
    blocks: Sequence[ContextBlock],
    history_messages: Sequence[ChatMessage] = (),
    task_messages: Sequence[ChatMessage | ToolResultMessage] = (),
    context_window: int = 128_000,
    reserve_output_tokens: int = 4096,
    safety_margin_tokens: int = 512,
    model: str = "gpt-4o",
    counter: TokenCounter | None = None,
    keep_recent_turns: int = 6,
    recall_store: dict[str, str] | None = None,
) -> tuple[list[ChatMessage | ToolResultMessage], AssemblyReport]:
    """Pure, deterministic priority-based context assembly with cache-friendly ordering."""
    tok = counter or TiktokenCounter()
    available = max(512, context_window - reserve_output_tokens - safety_margin_tokens)

    # 1. Deduplicate & mask old tool observations
    deduped_msgs, dedup_count = deduplicate_file_reads(task_messages)
    working_msgs, masked_count = apply_observation_masking(
        deduped_msgs, keep_recent_turns=keep_recent_turns, store=recall_store
    )
    history = list(history_messages)

    # 2. Check block minimums
    min_sum = sum(b.min_tokens for b in blocks if b.content)
    error_msg: str | None = None
    if min_sum > available:
        error_msg = (
            f"Minimum context requirements ({min_sum}) exceed available window ({available})."
        )

    # 3. Allocate block budgets: minimums first, then distribute remaining by priority * weight
    non_empty = [b for b in blocks if b.content.strip()]
    orig_tokens = {b.name: tok.count(b.content, model) for b in non_empty}
    alloc: dict[str, int] = {
        b.name: min(orig_tokens[b.name], b.min_tokens if error_msg is None else 0, b.max_tokens)
        for b in non_empty
    }

    msg_budget_reserve = sum(_msg_tokens(m, tok, model) for m in working_msgs[-keep_recent_turns:])
    block_budget_cap = max(256, available - min(msg_budget_reserve, available // 2))
    remaining = max(0, block_budget_cap - sum(alloc.values()))

    for b in sorted(non_empty, key=lambda x: (-x.priority, x.name)):
        if remaining <= 0:
            break
        cap = min(orig_tokens[b.name], b.max_tokens)
        need = max(0, cap - alloc[b.name])
        give = min(need, remaining)
        alloc[b.name] += give
        remaining -= give

    # 4. Render blocks (stable first for prompt caching, volatile second)
    ordered_blocks = sorted(non_empty, key=lambda b: (0 if b.stable else 1, -b.priority, b.name))
    sys_parts: list[str] = []
    user_parts: list[str] = []
    report_blocks: list[BlockAllocation] = []

    for b in ordered_blocks:
        target_tok = alloc.get(b.name, 0)
        orig = orig_tokens[b.name]
        if target_tok <= 0:
            report_blocks.append(
                BlockAllocation(
                    name=b.name,
                    original_tokens=orig,
                    allocated_tokens=0,
                    dropped=True,
                    reason="budget_exhausted",
                )
            )
            continue
        rendered = (
            _clip_to_tokens(b.content, target_tok, tok, model) if orig > target_tok else b.content
        )
        actual = tok.count(rendered, model)
        report_blocks.append(
            BlockAllocation(
                name=b.name,
                original_tokens=orig,
                allocated_tokens=actual,
                compressed=actual < orig,
                reason="compressed_to_budget" if actual < orig else "ok",
            )
        )
        if b.role == "system":
            sys_parts.append(rendered)
        else:
            user_parts.append(rendered)

    assembled: list[ChatMessage | ToolResultMessage] = []
    if sys_parts:
        assembled.append(ChatMessage(role="system", content="\n\n".join(sys_parts)))

    def _current_total() -> int:
        return (
            sum(_msg_tokens(m, tok, model) for m in assembled)
            + sum(_msg_tokens(m, tok, model) for m in history)
            + sum(_msg_tokens(ChatMessage(role="user", content=u), tok, model) for u in user_parts)
            + sum(_msg_tokens(m, tok, model) for m in working_msgs)
        )

    # Drop oldest history then oldest intermediate working_msgs to fit exact window
    while history and _current_total() > available:
        history.pop(0)
    if len(working_msgs) > keep_recent_turns:
        droppable = len(working_msgs) - keep_recent_turns
        while droppable > 0 and _current_total() > available:
            working_msgs.pop(0)
            droppable -= 1

    assembled.extend(history)
    if user_parts:
        assembled.append(ChatMessage(role="user", content="\n\n".join(user_parts)))
    assembled.extend(working_msgs)

    total_tok = sum(_msg_tokens(m, tok, model) for m in assembled)
    report = AssemblyReport(
        context_window=context_window,
        available_budget=available,
        total_tokens=total_tok,
        blocks=report_blocks,
        masked_tool_results=masked_count,
        deduped_files=dedup_count,
        error=error_msg,
    )
    return assembled, report
