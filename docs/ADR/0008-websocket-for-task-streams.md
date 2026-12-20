# ADR 0008: WebSocket for Real-Time Task Streams

- **Status:** Accepted
- **Date:** 2026-12-20

## Context
Phase 1 used SSE for simple chat streaming; Phase 3 requires long-lived, auto-resuming streams for task events and project-level updates with heartbeats and slow-consumer protection.

## Decision
Add `WS /api/ws/tasks/{task_id}?after_seq=N` (subscribe-before-replay to eliminate replay/live races, 20s heartbeat, bounded per-connection queue) and `WS /api/ws/projects/{id}` while keeping Phase 1 SSE chat intact.

## Consequences
- Clients reconnect with exponential backoff + jitter and resume seamlessly from `lastSeq` with zero gaps or duplicates.
