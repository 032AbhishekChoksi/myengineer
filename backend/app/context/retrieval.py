"""Hybrid code retrieval (FTS5 lexical + vector similarity fused via Reciprocal Rank Fusion)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.context.store import IndexStore
from app.llm.gateway import LLMGateway


class RetrievalQuery(BaseModel):
    """Query specification for hybrid code retrieval."""

    text: str
    k: int = Field(default=12, ge=1, le=50)
    mode: Literal["auto", "lexical", "semantic", "symbol"] = "auto"
    paths: list[str] | None = None
    exclude_tests: bool = False
    task_hints: list[str] = Field(default_factory=list)


class RetrievedChunk(BaseModel):
    """A ranked, merged code span with provenance reason."""

    path: str
    start_line: int
    end_line: int
    text: str
    score: float
    reason: str


_TEST_PATH_RE = re.compile(r"(?:^|/)(?:tests?/|test_[^/]+|[^/]+[._](?:test|spec)\.)")


def _looks_like_symbol_query(text: str) -> bool:
    s = text.strip()
    return bool(s) and " " not in s and bool(re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", s))


async def retrieve_code(
    *,
    query: RetrievalQuery,
    store: IndexStore,
    gateway: LLMGateway | None = None,
    embedding_mode: str = "off",
    embedding_model: str = "fake/fake-embed",
) -> list[RetrievedChunk]:
    """Execute hybrid retrieval with RRF, symbol lookup, task-hint boosts, and span merging."""
    mode = query.mode
    if mode == "auto" and _looks_like_symbol_query(query.text):
        mode = "symbol"

    rrf_scores: dict[str, float] = {}
    reasons: dict[str, list[str]] = {}
    k_rrf = 60.0

    # 1. Symbol short-circuit / exact+prefix lookup
    if mode in ("symbol", "auto"):
        sym_name = query.text.strip().split(".")[-1]
        syms = store.find_symbols(sym_name, limit=query.k * 2)
        if syms:
            for rank, sym in enumerate(syms, start=1):
                # Map symbol to its chunk(s) in that file
                chunks_in_file = store.search_fts(sym.name, limit=10, paths=[sym.file])
                for cid, _ in chunks_in_file:
                    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (2.0 / (k_rrf + rank))
                    reasons.setdefault(cid, []).append(f"symbol:{sym.name}")
            if mode == "symbol" and rrf_scores:
                pass

    # 2. Lexical FTS5 search
    if mode in ("auto", "lexical", "symbol"):
        lex_hits = store.search_fts(query.text, limit=query.k * 3, paths=query.paths)
        for rank, (cid, _) in enumerate(lex_hits, start=1):
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (1.0 / (k_rrf + rank))
            reasons.setdefault(cid, []).append(f"lexical#{rank}")

    # 3. Semantic vector search (privacy-gated: skipped when embedding_mode == 'off')
    if mode in ("auto", "semantic") and embedding_mode != "off" and gateway is not None:
        emb = await gateway.embed([query.text], model=embedding_model)
        if emb.embeddings:
            vec_hits = store.search_vectors(
                emb.embeddings[0],
                embedding_model=embedding_model,
                limit=query.k * 3,
                paths=query.paths,
            )
            for rank, (cid, _) in enumerate(vec_hits, start=1):
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (1.0 / (k_rrf + rank))
                reasons.setdefault(cid, []).append(f"semantic#{rank}")

    if not rrf_scores:
        return []

    chunk_map = store.get_chunks_by_ids(list(rrf_scores.keys()))
    hint_set = {h.replace("\\", "/") for h in query.task_hints}

    ranked: list[RetrievedChunk] = []
    for cid, base_score in rrf_scores.items():
        row = chunk_map.get(cid)
        if row is None:
            continue
        fpath = str(row["file"])
        if query.exclude_tests and _TEST_PATH_RE.search(fpath):
            continue

        score = base_score
        why = list(dict.fromkeys(reasons.get(cid, [])))
        if any(fpath in h or h in fpath for h in hint_set):
            score *= 1.6
            why.append("task_hint")
        elif _TEST_PATH_RE.search(fpath):
            score *= 0.75
            why.append("test_deboost")

        ranked.append(
            RetrievedChunk(
                path=fpath,
                start_line=int(row["start_line"]),
                end_line=int(row["end_line"]),
                text=str(row["text"]),
                score=round(score, 6),
                reason=", ".join(why),
            )
        )

    ranked.sort(key=lambda c: (-c.score, c.path, c.start_line))

    # Merge overlapping or adjacent spans in the same file
    merged: list[RetrievedChunk] = []
    for item in ranked:
        if (
            merged
            and merged[-1].path == item.path
            and item.start_line <= merged[-1].end_line + 3
            and item.end_line >= merged[-1].start_line
        ):
            prev = merged[-1]
            merged[-1] = RetrievedChunk(
                path=prev.path,
                start_line=min(prev.start_line, item.start_line),
                end_line=max(prev.end_line, item.end_line),
                text=prev.text if len(prev.text) >= len(item.text) else item.text,
                score=max(prev.score, item.score),
                reason=f"{prev.reason}; {item.reason}",
            )
        else:
            merged.append(item)
        if len(merged) >= query.k:
            break

    return merged[: query.k]
