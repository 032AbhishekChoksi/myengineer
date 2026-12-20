"""Tree-sitter multi-language symbol & reference extractor with best-effort resolution."""

from __future__ import annotations

import importlib
from typing import Literal

from pydantic import BaseModel
from tree_sitter import Language, Node, Parser

SymbolKind = Literal[
    "module",
    "class",
    "function",
    "method",
    "variable",
    "constant",
    "type",
    "interface",
    "enum",
]
RefKind = Literal["import", "call", "inherit", "use"]


class Symbol(BaseModel):
    """Extracted symbol definition."""

    id: str
    name: str
    qualified_name: str
    kind: SymbolKind
    file: str
    start_line: int
    end_line: int
    signature: str
    docstring: str | None = None
    parent_id: str | None = None
    exported: bool = True


class Reference(BaseModel):
    """Best-effort reference from a file/symbol to another symbol name."""

    from_file: str
    from_symbol_id: str | None = None
    to_name: str
    to_symbol_id: str | None = None
    line: int
    kind: RefKind


_LANG_SPECS: dict[str, tuple[str, str]] = {
    "python": ("tree_sitter_python", "language"),
    "typescript": ("tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree_sitter_typescript", "language_tsx"),
    "javascript": ("tree_sitter_javascript", "language"),
    "go": ("tree_sitter_go", "language"),
    "rust": ("tree_sitter_rust", "language"),
    "java": ("tree_sitter_java", "language"),
}

_PARSERS: dict[str, Parser] = {}


def _get_parser(language: str) -> Parser | None:
    if language in _PARSERS:
        return _PARSERS[language]
    spec = _LANG_SPECS.get(language)
    if spec is None:
        return None
    try:
        mod = importlib.import_module(spec[0])
        lang = Language(getattr(mod, spec[1])())
        parser = Parser(lang)
        _PARSERS[language] = parser
        return parser
    except Exception:
        return None


def _node_text(node: Node, src_bytes: bytes) -> str:
    return src_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _first_line(text: str) -> str:
    return text.splitlines()[0].strip()[:180] if text else ""


def _child_name(node: Node, src_bytes: bytes) -> str:
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return _node_text(name_node, src_bytes)
    for child in node.children:
        if child.type in ("identifier", "type_identifier", "property_identifier"):
            return _node_text(child, src_bytes)
    return ""


def parse_file_symbols(
    rel_path: str, content: str, language: str
) -> tuple[list[Symbol], list[Reference], bool]:
    """Extract symbols and references from a file using tree-sitter.

    Returns (symbols, references, parse_ok).
    """
    parser = _get_parser(language)
    if parser is None:
        return [], [], True

    src_bytes = content.encode("utf-8", errors="replace")
    tree = parser.parse(src_bytes)
    parse_ok = not tree.root_node.has_error

    symbols: list[Symbol] = []
    references: list[Reference] = []

    def _visit(node: Node, parent_sym: Symbol | None = None) -> None:
        ntype = node.type
        cur_sym = parent_sym

        # Definitions across Python, TS/JS, Go, Rust, Java
        kind: SymbolKind | None = None
        if ntype in ("class_definition", "class_declaration", "struct_item"):
            kind = "class"
        elif ntype in ("function_definition", "function_declaration", "function_item"):
            kind = "method" if parent_sym and parent_sym.kind == "class" else "function"
        elif ntype in ("method_definition", "method_declaration"):
            kind = "method"
        elif ntype in ("interface_declaration", "trait_item"):
            kind = "interface"
        elif ntype in ("type_alias_declaration", "type_declaration"):
            kind = "type"
        elif ntype in ("enum_declaration", "enum_item"):
            kind = "enum"

        if kind is not None:
            name = _child_name(node, src_bytes)
            if name:
                qname = f"{parent_sym.qualified_name}.{name}" if parent_sym else name
                sym_id = f"{rel_path}:{qname}:{node.start_point[0] + 1}"
                sig = _first_line(_node_text(node, src_bytes))
                exported = not name.startswith("_")
                sym = Symbol(
                    id=sym_id,
                    name=name,
                    qualified_name=qname,
                    kind=kind,
                    file=rel_path,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    signature=sig,
                    parent_id=parent_sym.id if parent_sym else None,
                    exported=exported,
                )
                symbols.append(sym)
                cur_sym = sym

        # References: imports & calls
        if ntype in (
            "import_statement",
            "import_from_statement",
            "import_declaration",
            "use_declaration",
        ):
            imp_txt = _first_line(_node_text(node, src_bytes))
            for tok in imp_txt.replace(",", " ").replace(";", " ").split():
                if tok in (
                    "import",
                    "from",
                    "as",
                    "use",
                    "const",
                    "let",
                    "var",
                    "require",
                    "{",
                    "}",
                ):
                    continue
                clean = tok.strip("\"'`(){}")
                if clean and len(clean) >= 2:
                    references.append(
                        Reference(
                            from_file=rel_path,
                            from_symbol_id=cur_sym.id if cur_sym else None,
                            to_name=clean.split(".")[-1],
                            line=node.start_point[0] + 1,
                            kind="import",
                        )
                    )
        elif ntype in ("call", "call_expression", "method_invocation"):
            fn_node = node.child_by_field_name("function") or node.child_by_field_name("name")
            if fn_node is not None:
                raw_fn = _node_text(fn_node, src_bytes).split(".")[-1].split("::")[-1].strip()
                if raw_fn and raw_fn.isidentifier():
                    references.append(
                        Reference(
                            from_file=rel_path,
                            from_symbol_id=cur_sym.id if cur_sym else None,
                            to_name=raw_fn,
                            line=node.start_point[0] + 1,
                            kind="call",
                        )
                    )

        for child in node.children:
            _visit(child, cur_sym)

    _visit(tree.root_node, None)
    return symbols, references, parse_ok


def resolve_references(symbols: list[Symbol], references: list[Reference]) -> list[Reference]:
    """Best-effort name resolution of References against indexed Symbols."""
    by_name: dict[str, list[Symbol]] = {}
    for s in symbols:
        by_name.setdefault(s.name, []).append(s)

    resolved: list[Reference] = []
    for ref in references:
        candidates = by_name.get(ref.to_name, [])
        if len(candidates) == 1:
            resolved.append(ref.model_copy(update={"to_symbol_id": candidates[0].id}))
        elif candidates:
            # Prefer same-file or exported symbol
            same_file = [c for c in candidates if c.file == ref.from_file]
            pick = same_file[0] if same_file else candidates[0]
            resolved.append(ref.model_copy(update={"to_symbol_id": pick.id}))
        else:
            resolved.append(ref)
    return resolved
