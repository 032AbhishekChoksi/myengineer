"""Project profile detection from manifest files with .myengineer/verify.yaml overrides."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

CommandKind = Literal[
    "install",
    "build",
    "test",
    "test_single",
    "lint",
    "typecheck",
    "format",
    "run",
]

_MANIFEST_FILES = (
    "pyproject.toml",
    "setup.cfg",
    "pytest.ini",
    "tox.ini",
    "requirements.txt",
    "requirements-dev.txt",
    "package.json",
    "tsconfig.json",
    "vitest.config.ts",
    "vitest.config.js",
    "jest.config.ts",
    "jest.config.js",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
    "Makefile",
    "README.md",
    ".myengineer/verify.yaml",
)


class CommandSpec(BaseModel):
    """A single verification or build command specification."""

    command: str
    cwd: str = "."
    timeout_s: int = Field(default=120, ge=5, le=3600)
    env: dict[str, str] = Field(default_factory=dict)


class VerifyOverrides(BaseModel):
    """Validated schema for .myengineer/verify.yaml overrides."""

    languages: list[str] | None = None
    test_framework: str | None = None
    commands: dict[CommandKind, list[CommandSpec]] = Field(default_factory=dict)


class ProjectProfile(BaseModel):
    """Detected build, lint, typecheck, and test profile for a workspace."""

    languages: list[str] = Field(default_factory=list)
    package_managers: list[str] = Field(default_factory=list)
    commands: dict[CommandKind, list[CommandSpec]] = Field(default_factory=dict)
    test_framework: str | None = None
    entrypoints: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)
    manifest_hash: str = ""


class ProfileDetector:
    """Manifest-hash-cached project profile detector."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, str], ProjectProfile] = {}

    def compute_manifest_hash(self, workspace_root: Path) -> str:
        h = hashlib.sha256()
        for rel in _MANIFEST_FILES:
            p = workspace_root / rel
            if p.is_file():
                try:
                    data = p.read_bytes()
                    h.update(rel.encode("utf-8"))
                    h.update(hashlib.sha256(data).digest())
                except OSError:
                    continue
        return h.hexdigest()[:16]

    def detect(self, workspace_root: Path) -> ProjectProfile:
        root = workspace_root.resolve()
        mhash = self.compute_manifest_hash(root)
        key = (str(root), mhash)
        if key in self._cache:
            return self._cache[key]
        profile = detect_project_profile(root, manifest_hash=mhash)
        self._cache[key] = profile
        return profile


def _add_cmd(
    commands: dict[CommandKind, list[CommandSpec]],
    kind: CommandKind,
    cmd: str,
    *,
    cwd: str = ".",
    timeout_s: int = 120,
) -> None:
    bucket = commands.setdefault(kind, [])
    if not any(c.command == cmd and c.cwd == cwd for c in bucket):
        bucket.append(CommandSpec(command=cmd, cwd=cwd, timeout_s=timeout_s))


def detect_project_profile(workspace_root: Path, *, manifest_hash: str = "") -> ProjectProfile:
    """Detect languages, package managers, and verification commands from workspace manifests."""
    root = workspace_root.resolve()
    languages: list[str] = []
    package_managers: list[str] = []
    commands: dict[CommandKind, list[CommandSpec]] = {}
    evidence: list[str] = []
    entrypoints: list[str] = []
    test_framework: str | None = None

    def _add_lang(lang: str) -> None:
        if lang not in languages:
            languages.append(lang)

    def _add_pm(pm: str) -> None:
        if pm not in package_managers:
            package_managers.append(pm)

    # 1. Python manifests
    pyproject_path = root / "pyproject.toml"
    has_python = False
    if pyproject_path.is_file():
        has_python = True
        _add_lang("python")
        evidence.append("pyproject.toml")
        try:
            data = tomllib.loads(pyproject_path.read_text(encoding="utf-8", errors="replace"))
        except tomllib.TOMLDecodeError:
            data = {}
        tool = data.get("tool", {}) if isinstance(data, dict) else {}
        deps_blob = json.dumps(data).lower()
        if (root / "uv.lock").is_file():
            _add_pm("uv")
            _add_cmd(commands, "install", "uv sync")
        elif (root / "poetry.lock").is_file() or "poetry" in tool:
            _add_pm("poetry")
            _add_cmd(commands, "install", "poetry install")
        else:
            _add_pm("pip")
            _add_cmd(commands, "install", "pip install -e .")

        if "pytest" in tool or "pytest" in deps_blob or (root / "pytest.ini").is_file():
            test_framework = test_framework or "pytest"
            _add_cmd(commands, "test", "pytest -q")
            _add_cmd(commands, "test_single", "pytest -q {target}")
            evidence.append("pyproject.toml:pytest")
        if "ruff" in tool or "ruff" in deps_blob:
            _add_cmd(commands, "lint", "ruff check .")
            _add_cmd(commands, "format", "ruff format --check .")
            evidence.append("pyproject.toml:ruff")
        if "mypy" in tool or "mypy" in deps_blob:
            _add_cmd(commands, "typecheck", "mypy .")
            evidence.append("pyproject.toml:mypy")

    if (
        (root / "pytest.ini").is_file()
        or (root / "setup.cfg").is_file()
        or (root / "tox.ini").is_file()
    ):
        has_python = True
        _add_lang("python")
        if (root / "pytest.ini").is_file():
            evidence.append("pytest.ini")
            test_framework = test_framework or "pytest"
            _add_cmd(commands, "test", "pytest -q")
            _add_cmd(commands, "test_single", "pytest -q {target}")
        if (root / "setup.cfg").is_file():
            evidence.append("setup.cfg")
            cfg_txt = (root / "setup.cfg").read_text(encoding="utf-8", errors="replace").lower()
            if "pytest" in cfg_txt:
                test_framework = test_framework or "pytest"
                _add_cmd(commands, "test", "pytest -q")
                _add_cmd(commands, "test_single", "pytest -q {target}")

    if (root / "requirements.txt").is_file():
        has_python = True
        _add_lang("python")
        _add_pm("pip")
        _add_cmd(commands, "install", "pip install -r requirements.txt")
        evidence.append("requirements.txt")

    if has_python and "test" not in commands:
        # Check for tests/ directory -> unittest or pytest fallback
        if (root / "tests").is_dir() or any(root.glob("test_*.py")):
            test_framework = test_framework or "unittest"
            _add_cmd(commands, "test", "python -m unittest discover -q")
            _add_cmd(commands, "test_single", "python -m unittest {target}")
            evidence.append("python:unittest_fallback")

    for py_entry in ("main.py", "app.py", "src/main.py", "app/main.py"):
        if (root / py_entry).is_file():
            entrypoints.append(py_entry)

    # 2. Node / TypeScript manifests (root or monorepo packages/*, frontend/)
    pkg_candidates = [root / "package.json"]
    for sub in ("frontend", "backend", "web", "app"):
        if (root / sub / "package.json").is_file():
            pkg_candidates.append(root / sub / "package.json")
    if (root / "packages").is_dir():
        for p in sorted((root / "packages").glob("*/package.json"))[:6]:
            pkg_candidates.append(p)

    for pkg_path in pkg_candidates:
        if not pkg_path.is_file():
            continue
        rel_cwd = "." if pkg_path.parent == root else pkg_path.parent.relative_to(root).as_posix()
        rel_label = pkg_path.relative_to(root).as_posix()
        evidence.append(rel_label)
        try:
            pkg: dict[str, Any] = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            pkg = {}

        is_ts = (pkg_path.parent / "tsconfig.json").is_file() or "typescript" in json.dumps(
            pkg
        ).lower()
        _add_lang("typescript" if is_ts else "javascript")
        if (pkg_path.parent / "pnpm-lock.yaml").is_file() or (root / "pnpm-lock.yaml").is_file():
            _add_pm("pnpm")
            pm_run = "pnpm"
            _add_cmd(commands, "install", "pnpm install", cwd=rel_cwd)
        elif (pkg_path.parent / "yarn.lock").is_file() or (root / "yarn.lock").is_file():
            _add_pm("yarn")
            pm_run = "yarn"
            _add_cmd(commands, "install", "yarn install", cwd=rel_cwd)
        else:
            _add_pm("npm")
            pm_run = "npm run"
            _add_cmd(commands, "install", "npm install", cwd=rel_cwd)

        scripts = pkg.get("scripts", {}) if isinstance(pkg.get("scripts"), dict) else {}
        deps_all = {
            **(pkg.get("dependencies") or {}),
            **(pkg.get("devDependencies") or {}),
        }
        if "vitest" in deps_all or "vitest" in str(scripts.get("test", "")).lower():
            test_framework = test_framework or "vitest"
            _add_cmd(commands, "test", "npx vitest run", cwd=rel_cwd)
            _add_cmd(commands, "test_single", "npx vitest run {target}", cwd=rel_cwd)
        elif "jest" in deps_all or "jest" in str(scripts.get("test", "")).lower():
            test_framework = test_framework or "jest"
            _add_cmd(commands, "test", "npx jest --runInBand", cwd=rel_cwd)
            _add_cmd(commands, "test_single", "npx jest --runInBand {target}", cwd=rel_cwd)
        elif "test" in scripts and "no test specified" not in str(scripts["test"]).lower():
            _add_cmd(commands, "test", f"{pm_run} test", cwd=rel_cwd)
            _add_cmd(commands, "test_single", f"{pm_run} test -- {{target}}", cwd=rel_cwd)

        if "build" in scripts:
            _add_cmd(commands, "build", f"{pm_run} build", cwd=rel_cwd)
        if "lint" in scripts:
            _add_cmd(commands, "lint", f"{pm_run} lint", cwd=rel_cwd)
        if "typecheck" in scripts:
            _add_cmd(commands, "typecheck", f"{pm_run} typecheck", cwd=rel_cwd)
        elif is_ts:
            _add_cmd(commands, "typecheck", "npx tsc --noEmit", cwd=rel_cwd)

    # 3. Go
    if (root / "go.mod").is_file():
        _add_lang("go")
        _add_pm("go")
        evidence.append("go.mod")
        _add_cmd(commands, "build", "go build ./...")
        _add_cmd(commands, "test", "go test ./...")
        _add_cmd(commands, "test_single", "go test -run {target} ./...")
        _add_cmd(commands, "lint", "go vet ./...")

    # 4. Rust
    if (root / "Cargo.toml").is_file():
        _add_lang("rust")
        _add_pm("cargo")
        evidence.append("Cargo.toml")
        _add_cmd(commands, "build", "cargo build")
        _add_cmd(commands, "test", "cargo test")
        _add_cmd(commands, "test_single", "cargo test {target}")
        _add_cmd(commands, "lint", "cargo clippy -- -D warnings")

    # 5. Java (Maven)
    if (root / "pom.xml").is_file():
        _add_lang("java")
        _add_pm("maven")
        evidence.append("pom.xml")
        _add_cmd(commands, "build", "mvn -q compile")
        _add_cmd(commands, "test", "mvn -q test")
        _add_cmd(commands, "test_single", "mvn -q -Dtest={target} test")

    # 6. Makefile / README fallback
    if (root / "Makefile").is_file():
        evidence.append("Makefile")
        mk = (root / "Makefile").read_text(encoding="utf-8", errors="replace")
        for target_name, kind in (
            ("test", "test"),
            ("lint", "lint"),
            ("typecheck", "typecheck"),
            ("build", "build"),
        ):
            if re.search(rf"^{target_name}:", mk, re.MULTILINE) and kind not in commands:
                _add_cmd(commands, kind, f"make {target_name}")  # type: ignore[arg-type]

    confidence = 0.0
    if evidence:
        confidence = min(0.95, 0.45 + 0.15 * len(set(evidence)))
    elif (root / "README.md").is_file():
        readme = (root / "README.md").read_text(encoding="utf-8", errors="replace")
        m = re.search(r"```(?:bash|sh)\n(.*?)```", readme, re.DOTALL)
        if m:
            for line in m.group(1).splitlines():
                line = line.strip()
                if line.startswith(("pytest", "npm test", "go test", "cargo test")):
                    _add_cmd(commands, "test", line)
                    evidence.append("README.md:code_block")
                    confidence = 0.35
                    break

    # 7. Overrides (.myengineer/verify.yaml) always win
    override_path = root / ".myengineer" / "verify.yaml"
    if override_path.is_file():
        try:
            raw_ov = yaml.safe_load(override_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw_ov, dict):
                ov = VerifyOverrides.model_validate(raw_ov)
                if ov.languages is not None:
                    languages = ov.languages
                if ov.test_framework is not None:
                    test_framework = ov.test_framework
                for k, specs in ov.commands.items():
                    commands[k] = specs
                evidence.append(".myengineer/verify.yaml")
                confidence = 1.0
        except Exception:
            evidence.append(".myengineer/verify.yaml:invalid")

    return ProjectProfile(
        languages=languages,
        package_managers=package_managers,
        commands=commands,
        test_framework=test_framework,
        entrypoints=entrypoints,
        confidence=round(confidence, 2),
        evidence=evidence,
        manifest_hash=manifest_hash,
    )
