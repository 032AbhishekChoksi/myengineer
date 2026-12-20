# Engineering Backlog

## Phase 2 Preparation: Tool Registry & Single-Agent Loop
- **Issue #1 — Tool Registry & Sandbox Execution Interface**: Define a `Tool` ABC and `ToolRegistry` with JSON-schema parameter validation, workspace path-jail enforcement, and execution timeouts.
- **Issue #2 — Single-Agent ReAct / Tool-Calling Loop**: Extend `LLMRequest` and `LLMProvider` adapters to support `tools` and `tool_calls` in `ContentPart`, then implement the bounded agent loop streaming step events over SSE.
- **Issue #3 — Streaming Structured Output**: Add optional JSON-schema enforcement for streaming tool arguments.
- **Issue #4 — Frontend Markdown & Diff Rendering**: Render assistant markdown, code blocks, and file diffs in `ChatPanel`.
