# ADR-0014: Verification Parsers, Attempt Memory, and Test-Tampering Guard

## Context
Phase 6 requires structured failure extraction across Python, TypeScript/JS, Go, and Rust, plus bounded debug attempts that do not repeat failed patches or hide failures by deleting/skipping tests.

## Decision
- **Parser Plugin Interface (`app/verify/parsers.py`):** Prefer machine-readable formats (`pytest-json-report`, JUnit XML, `jest --json`, `ruff --output-format json`, `go test -json`) with tolerant regex fallbacks and a `GenericFallbackParser` so unknown output never crashes the loop.
- **Attempt Memory & Rollback (`app/core/debug_loop.py`):** Every attempt snapshots `HEAD`, requires `submit_diagnosis` before patching, computes normalized diff similarity (`>= 0.90` rejected), and rolls back failed attempts unless failure count decreased without regressions.
- **Tampering Guard (`app/verify/tamper.py`):** Pure diff analyzer detects deleted tests, `skip`/`xfail`/`.only`, weakened assertions, lint/type suppressions (`# noqa`, `# type: ignore`, `eslint-disable`), and leftover debug statements, persisting `IntegrityFlag`s for human review.
