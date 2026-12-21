# ADR 0019: GitHub Auth Model and Shadow-Git Snapshots

## Status
Accepted

## Context
Agent step snapshots must not pollute imported repository commit histories, and credentials must never enter sandboxes or `.git/config`.

## Decision
- **GitHub Auth:** `GitHubClient` supports both GitHub App installation tokens (recommended for server) and fine-grained PATs (local), leased host-side via `CredentialBroker` (`CredentialLease` refuses `str`/`repr`/`pickle`/`json`).
- **Shadow-Git Snapshots:** `ShadowSnapshotManager` stores step snapshots in an external bare `--git-dir` with `--work-tree <workspace>`, leaving the user's `.git` branch history untouched until explicit `git_commit` / `push_branch`.
