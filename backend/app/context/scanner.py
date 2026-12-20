"""Workspace file scanning, ignore rules, language detection, and secret hygiene."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

_DEFAULT_IGNORE_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "env",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        ".next",
        ".nuxt",
        "coverage",
    }
)

_DEFAULT_IGNORE_FILES = (
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "Cargo.lock",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.pyc",
    "*.pyo",
    "*.so",
    "*.dll",
    "*.exe",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.webp",
    "*.ico",
    "*.pdf",
    "*.zip",
    "*.tar",
    "*.gz",
    "*.db",
    "*.sqlite",
    "*.sqlite3",
)

_SECRET_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "*credentials*.json",
    "*secrets*.json",
    "*secret*.yaml",
    "*secret*.yml",
)

_SECRET_VALUE_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)(?:api_key|secret_key|password|token)\s*[:=]\s*['\"][^'\"]{12,}['\"]"),
)

_EXT_LANG_MAP = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".md": "markdown",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".toml": "toml",
}

MAX_INDEX_FILE_BYTES = 512 * 1024


def is_secret_file(rel_path: str) -> bool:
    """Return True if the filename matches credential/key/env patterns."""
    name = Path(rel_path).name
    return any(fnmatch.fnmatch(name, pat) for pat in _SECRET_FILE_PATTERNS)


def redact_secrets(text: str) -> str:
    """Redact inline secret/API-key patterns from text before indexing or prompting."""
    out = text
    for pat in _SECRET_VALUE_PATTERNS:
        out = pat.sub("[REDACTED_SECRET]", out)
    return out


def detect_language(path: Path, sample: str = "") -> str:
    """Detect source language by file extension or shebang."""
    ext = path.suffix.lower()
    if ext in _EXT_LANG_MAP:
        return _EXT_LANG_MAP[ext]
    first_line = sample.splitlines()[0] if sample else ""
    if first_line.startswith("#!"):
        if "python" in first_line:
            return "python"
        if "node" in first_line:
            return "javascript"
    return "unknown"


def _load_ignore_patterns(workspace_root: Path) -> list[str]:
    patterns: list[str] = list(_DEFAULT_IGNORE_FILES)
    for fname in (".gitignore", ".myengineer/ignore"):
        p = workspace_root / fname
        if p.is_file():
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if s and not s.startswith("#"):
                    patterns.append(s.rstrip("/"))
    return patterns


def scan_workspace_files(workspace_root: Path) -> list[Path]:
    """Return sorted workspace-relative paths eligible for indexing (excluding secrets/binaries)."""
    root = workspace_root.resolve()
    if not root.is_dir():
        return []
    ignore_pats = _load_ignore_patterns(root)
    results: list[Path] = []

    def _walk(cur: Path) -> None:
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for entry in entries:
            rel = entry.relative_to(root).as_posix()
            name = entry.name
            if entry.is_dir():
                if name in _DEFAULT_IGNORE_DIRS or any(
                    fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel, pat) for pat in ignore_pats
                ):
                    continue
                _walk(entry)
                continue
            if not entry.is_file():
                continue
            if is_secret_file(rel):
                continue
            if any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel, pat) for pat in ignore_pats):
                continue
            try:
                if entry.stat().st_size > MAX_INDEX_FILE_BYTES:
                    continue
            except OSError:
                continue
            results.append(Path(rel))

    _walk(root)
    return results
