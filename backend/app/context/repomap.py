"""Deterministic, personalized PageRank repo map fitted to an exact token budget."""

from __future__ import annotations

from pathlib import Path

import networkx as nx  # type: ignore[import-untyped]

from app.context.scanner import scan_workspace_files
from app.context.store import IndexStore
from app.context.tokenizer import TiktokenCounter, TokenCounter


def build_repo_map(
    *,
    workspace_root: Path,
    store: IndexStore | None = None,
    focus_files: list[str] | None = None,
    budget_tokens: int = 1500,
    counter: TokenCounter | None = None,
) -> str:
    """Build a deterministic, PageRank-ordered repo map within budget_tokens."""
    tok = counter or TiktokenCounter()
    if budget_tokens <= 40:
        return ""

    symbols = store.get_all_symbols() if store is not None else []
    refs = store.get_all_references() if store is not None else []

    if not symbols:
        # Fallback to deterministic file tree when index is unavailable/empty
        files = [p.as_posix() for p in scan_workspace_files(workspace_root)]
        lines: list[str] = []
        for f in files:
            cand = "\n".join([*lines, f])
            if tok.count(cand) > budget_tokens:
                break
            lines.append(f)
        return "\n".join(lines) or "(empty workspace)"

    # Build file-level reference graph
    files_set = sorted({s.file for s in symbols})
    sym_by_id = {s.id: s for s in symbols}
    sym_by_name: dict[str, list[str]] = {}
    for s in symbols:
        sym_by_name.setdefault(s.name, []).append(s.file)

    graph = nx.DiGraph()
    for f in files_set:
        graph.add_node(f)

    for ref in refs:
        target_files: list[str] = []
        if ref.to_symbol_id and ref.to_symbol_id in sym_by_id:
            target_files = [sym_by_id[ref.to_symbol_id].file]
        elif ref.to_name in sym_by_name:
            target_files = sym_by_name[ref.to_name][:2]
        for tf in target_files:
            if tf != ref.from_file and tf in graph:
                w = graph[ref.from_file][tf]["weight"] if graph.has_edge(ref.from_file, tf) else 0.0
                graph.add_edge(ref.from_file, tf, weight=w + 1.0)

    focus_set = {f.replace("\\", "/") for f in (focus_files or [])}
    if graph.number_of_edges() > 0:
        personalization = {
            f: (5.0 if any(f in foc or foc in f for foc in focus_set) else 1.0) for f in files_set
        }
        scores = nx.pagerank(graph, personalization=personalization, weight="weight")
    else:
        scores = {
            f: (5.0 if any(f in foc or foc in f for foc in focus_set) else 1.0) for f in files_set
        }

    ranked_files = sorted(files_set, key=lambda f: (-scores.get(f, 0.0), f))
    syms_by_file: dict[str, list[str]] = {}
    for s in symbols:
        if s.kind in ("class", "function", "method", "interface", "type", "enum"):
            syms_by_file.setdefault(s.file, []).append(f"  L{s.start_line}: {s.signature}")

    def _render_n(max_files: int, max_syms_per_file: int) -> str:
        out: list[str] = []
        for f in ranked_files[:max_files]:
            out.append(f"{f}:")
            file_syms = syms_by_file.get(f, [])
            for line in file_syms[:max_syms_per_file]:
                out.append(line)
            if len(file_syms) > max_syms_per_file:
                out.append("  ⋮")
        if len(ranked_files) > max_files:
            out.append(f"⋮ ({len(ranked_files) - max_files} more files)")
        return "\n".join(out)

    # Binary search on number of files to fit budget_tokens deterministically
    lo, hi = 1, len(ranked_files)
    best = _render_n(1, 3)
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = _render_n(mid, 8)
        if tok.count(cand) <= budget_tokens:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1

    # Final trim if even 1 file exceeded a tiny budget
    while tok.count(best) > budget_tokens and "\n" in best:
        best = best.rsplit("\n", 1)[0]
    return best
