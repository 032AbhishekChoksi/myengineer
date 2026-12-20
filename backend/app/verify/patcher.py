"""Unified-diff patcher (atomic, +-2 line fuzz) and fast post-edit syntax checker."""

from __future__ import annotations

import ast
from pathlib import Path

from pydantic import BaseModel, Field
from unidiff import PatchSet  # type: ignore[attr-defined]

from app.errors import PathTraversalError
from app.sandbox.path_safety import normalize_workspace_relpath, resolve_workspace_path

_TS_PARSERS: dict[str, object] = {}


class PatchResult(BaseModel):
    """Result of an atomic multi-file unified diff application."""

    applied: bool
    changed_files: list[str] = Field(default_factory=list)
    error: str | None = None
    syntax_warnings: list[str] = Field(default_factory=list)


def check_syntax(rel_path: str, content: str) -> str | None:
    """Run a fast local syntax check (Python ast + tree-sitter where available)."""
    ext = Path(rel_path).suffix.lower()
    if ext == ".py":
        try:
            ast.parse(content, filename=rel_path)
            return None
        except SyntaxError as exc:
            return f"SyntaxError in {rel_path}:{exc.lineno}: {exc.msg}"

    lang_mod_map = {
        ".ts": ("tree_sitter_typescript", "language_typescript"),
        ".tsx": ("tree_sitter_typescript", "language_tsx"),
        ".js": ("tree_sitter_javascript", "language"),
        ".jsx": ("tree_sitter_javascript", "language"),
        ".go": ("tree_sitter_go", "language"),
        ".rs": ("tree_sitter_rust", "language"),
        ".java": ("tree_sitter_java", "language"),
    }
    spec = lang_mod_map.get(ext)
    if spec is None:
        return None
    try:
        import importlib

        from tree_sitter import Language, Parser

        parser = _TS_PARSERS.get(ext)
        if parser is None:
            mod = importlib.import_module(spec[0])
            lang_fn = getattr(mod, spec[1])
            parser = Parser(Language(lang_fn()))
            _TS_PARSERS[ext] = parser
        tree = parser.parse(content.encode("utf-8"))  # type: ignore[attr-defined]
        if tree.root_node.has_error:
            return f"Syntax/parse error detected in {rel_path}"
    except Exception:
        return None
    return None


def _apply_hunks_with_fuzz(
    original_lines: list[str], hunks: list[object], max_fuzz: int = 2
) -> tuple[list[str], str | None]:
    lines = list(original_lines)
    offset = 0
    for h_idx, hunk in enumerate(hunks, start=1):
        expected: list[str] = []
        replacement: list[str] = []
        for line in hunk:  # type: ignore[attr-defined]
            val = line.value
            if line.is_context:
                expected.append(val)
                replacement.append(val)
            elif line.is_removed:
                expected.append(val)
            elif line.is_added:
                replacement.append(val)

        target_start = max(0, int(hunk.source_start) - 1 + offset)  # type: ignore[attr-defined]
        if not expected:
            lines[target_start:target_start] = replacement
            offset += len(replacement)
            continue

        matched_at: int | None = None
        for delta in [0, *[d for k in range(1, max_fuzz + 1) for d in (-k, k)]]:
            pos = target_start + delta
            if pos < 0 or pos + len(expected) > len(lines):
                continue
            if [x.rstrip("\r\n") for x in lines[pos : pos + len(expected)]] == [
                x.rstrip("\r\n") for x in expected
            ]:
                matched_at = pos
                break

        if matched_at is None:
            actual_preview = "".join(lines[target_start : target_start + len(expected)])[:200]
            exp_preview = "".join(expected)[:200]
            return lines, (
                f"Hunk #{h_idx} failed to match near line {target_start + 1}. "
                f"Expected:\n{exp_preview}\nActual:\n{actual_preview}"
            )

        lines[matched_at : matched_at + len(expected)] = replacement
        offset += len(replacement) - len(expected)
    return lines, None


def apply_unified_diff(workspace_root: Path, diff_text: str, *, max_fuzz: int = 2) -> PatchResult:
    """Validate and atomically apply a unified diff inside workspace_root."""
    try:
        patch_set = PatchSet(diff_text)
    except Exception as exc:
        return PatchResult(applied=False, error=f"Invalid unified diff: {exc}")

    if not patch_set:
        return PatchResult(applied=False, error="Empty patch: no file hunks found.")

    staged: list[tuple[Path, str, str | None]] = []
    syntax_warnings: list[str] = []

    for pf in patch_set:
        raw_path = pf.path
        try:
            rel_path = normalize_workspace_relpath(raw_path)
            target = resolve_workspace_path(workspace_root, rel_path)
        except PathTraversalError as exc:
            return PatchResult(applied=False, error=str(exc))

        if pf.is_removed_file:
            staged.append((target, rel_path, None))
            continue

        if pf.is_added_file:
            new_lines = [line.value for hunk in pf for line in hunk if not line.is_removed]
            new_content = "".join(new_lines)
        else:
            if not target.is_file():
                return PatchResult(applied=False, error=f"Target file not found: {rel_path}")
            orig_lines = target.read_text(encoding="utf-8", errors="replace").splitlines(
                keepends=True
            )
            updated_lines, err = _apply_hunks_with_fuzz(orig_lines, list(pf), max_fuzz=max_fuzz)
            if err is not None:
                return PatchResult(applied=False, error=f"{rel_path}: {err}")
            new_content = "".join(updated_lines)

        syn = check_syntax(rel_path, new_content)
        if syn:
            syntax_warnings.append(syn)
        staged.append((target, rel_path, new_content))

    # Atomic commit to disk after all files validated
    changed: list[str] = []
    for target, rel_path, content in staged:
        if content is None:
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        changed.append(rel_path)

    return PatchResult(applied=True, changed_files=changed, syntax_warnings=syntax_warnings)
