# ADR 0009: Git-Based Workspace Snapshots

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Users need per-step file diffs and the ability to roll back an agent's changes safely.

## Decision
Initialize a local git repository in each project workspace (`ensure_git_repo`) and create a commit after each step that mutates files (`step N: <summary>`).

## Consequences
- `POST /api/tasks/{id}/rollback` can reset the workspace to any step snapshot (`git reset --hard` + `git clean -fd`) when no task is running.
- Git remote/GitHub integration remains out of scope for Phase 2/3.
