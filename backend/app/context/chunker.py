"""AST-aware code chunker with signature/parent context and line-based fallback."""

from __future__ import annotations

import hashlib

from pydantic import BaseModel

from app.context.symbols import Symbol
from app.context.tokenizer import TiktokenCounter, TokenCounter


class CodeChunk(BaseModel):
    """A retrievable code chunk with stable identity and token count."""

    id: str
    file: str
    start_line: int
    end_line: int
    text: str
    text_hash: str
    token_count: int
    symbol_id: str | None = None


def _chunk_id(file: str, symbol_id: str | None, start_line: int, text_hash: str) -> str:
    raw = f"{file}|{symbol_id or start_line}|{text_hash[:12]}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def chunk_file(
    rel_path: str,
    content: str,
    symbols: list[Symbol],
    *,
    target_tokens: int = 320,
    max_tokens: int = 512,
    counter: TokenCounter | None = None,
) -> list[CodeChunk]:
    """Produce AST-aware chunks from symbols, falling back to overlapping line chunks."""
    tok = counter or TiktokenCounter()
    lines = content.splitlines()
    if not lines:
        return []

    chunks: list[CodeChunk] = []
    covered: set[int] = set()

    # 1. AST-aware chunks for top-level/member symbols (preferring methods/functions/classes)
    for sym in symbols:
        if sym.kind == "class" and any(s.parent_id == sym.id for s in symbols):
            # Large classes with child methods are chunked by member; still include header if small
            continue
        s_idx = max(0, sym.start_line - 1)
        e_idx = min(len(lines), sym.end_line)
        snippet = "\n".join(lines[s_idx:e_idx])
        header = f"# {rel_path} :: {sym.qualified_name}\n"
        body = header + snippet
        tcount = tok.count(body)
        if tcount <= max_tokens:
            thash = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
            chunks.append(
                CodeChunk(
                    id=_chunk_id(rel_path, sym.id, sym.start_line, thash),
                    file=rel_path,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    text=body,
                    text_hash=thash,
                    token_count=tcount,
                    symbol_id=sym.id,
                )
            )
            covered.update(range(s_idx, e_idx))

    # 2. Line-based fallback for uncovered regions (or parse-failed files)
    if len(covered) < len(lines):
        step_lines = 45
        overlap = 8
        idx = 0
        while idx < len(lines):
            # Skip already-covered blocks when possible
            if idx in covered and all(
                i in covered for i in range(idx, min(len(lines), idx + step_lines))
            ):
                idx += step_lines
                continue
            end = min(len(lines), idx + step_lines)
            body = f"# {rel_path} L{idx + 1}-{end}\n" + "\n".join(lines[idx:end])
            tcount = tok.count(body)
            while tcount > max_tokens and end > idx + 5:
                end = idx + max(5, (end - idx) // 2)
                body = f"# {rel_path} L{idx + 1}-{end}\n" + "\n".join(lines[idx:end])
                tcount = tok.count(body)
            thash = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
            chunks.append(
                CodeChunk(
                    id=_chunk_id(rel_path, None, idx + 1, thash),
                    file=rel_path,
                    start_line=idx + 1,
                    end_line=end,
                    text=body,
                    text_hash=thash,
                    token_count=tcount,
                    symbol_id=None,
                )
            )
            if end >= len(lines):
                break
            idx = max(idx + 1, end - overlap)

    return chunks
