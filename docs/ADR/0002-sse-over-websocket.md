# ADR 0002: Server-Sent Events (SSE) vs WebSocket for Chat Streaming

## Status
Accepted

## Context
Chat responses stream token-by-token from the backend to the browser and must support clean cancellation when the user clicks Stop.

## Decision
Use HTTP `POST /api/projects/{id}/chat` returning `text/event-stream` (SSE) with typed events (`delta`, `usage`, `error`, `done`), consumed by the frontend via `fetch` + `ReadableStream` and `AbortController`.

## Consequences
- Standard HTTP semantics, proxies, and `AbortController` cancellation work cleanly without WebSocket connection state management.
- Unidirectional server-to-client streaming fits request/response LLM turns; bidirectional agent approvals in future phases can either use separate REST endpoints or upgrade to WebSockets if needed.
