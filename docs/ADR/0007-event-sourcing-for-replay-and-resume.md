# ADR 0007: Event Sourcing for Task Replay and Resume

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Tasks run asynchronously in the background; clients may disconnect, reload the page, or reopen finished tasks.

## Decision
Persist every task event in `events` with an atomic, monotonically increasing per-task `seq` (`UniqueConstraint("task_id", "seq")`), coalescing high-volume `thought_delta` and `tool_output_delta` frames in a 50ms window.

## Consequences
- Persisted events are the single source of truth for replay (`GET /api/tasks/{id}/events?after_seq=`) and WebSocket resume (`WS /api/ws/tasks/{id}?after_seq=`).
