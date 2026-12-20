# Task & Project WebSocket Event Reference

All task events are persisted in the `events` table with a monotonically increasing per-task `seq` and streamed over `WS /api/ws/tasks/{task_id}?after_seq=N`.

## Wire Envelope (`v: 1`)

```json
{
  "v": 1,
  "seq": 12,
  "type": "tool_call_started",
  "ts": "2026-12-20T01:45:00.123456Z",
  "payload": {
    "step": 2,
    "tool_call_id": "call_abc",
    "tool_name": "run_command",
    "args": { "command": "pytest -q" }
  }
}
```

## Task Event Types

| Type | Key `payload` Fields | Notes |
| --- | --- | --- |
| `task_started` | `project_id`, `goal`, `model` | Emitted once when execution begins |
| `thought_delta` | `step`, `delta` | Coalesced in a 50ms window before DB persist & fan-out |
| `assistant_message` | `step`, `content` | Complete assistant text for a step |
| `tool_call_started` | `step`, `tool_call_id`, `tool_name`, `args` | Emitted before tool execution |
| `tool_output_delta` | `step`, `tool_call_id`, `stream` (`stdout`\|`stderr`), `delta` | Coalesced in a 50ms window |
| `tool_call_finished` | `step`, `tool_call_id`, `tool_name`, `is_error`, `duration_ms`, `content_preview`, `commit_sha` | Includes git snapshot SHA if files changed |
| `file_changed` | `step`, `path`, `kind` (`create`\|`modify`\|`delete`), `diff_text` | Unified diff text |
| `approval_requested` | `step`, `approval_id`, `tool_call_id`, `tool_name`, `args`, `risk`, `reason` | Pauses loop until resolved or expired |
| `approval_resolved` | `step`, `approval_id`, `tool_call_id`, `decision` (`approved`\|`denied`\|`expired`), `reason` | Resumes loop |
| `usage_update` | `step`, `input_tokens`, `output_tokens`, `total_input_tokens`, `total_output_tokens`, `cost_usd` | Cumulative task usage |
| `budget_warning` | `metric`, `current`, `limit`, `message` | Emitted at 80% of step budget |
| `error` | `code`, `message`, `step` | Non-fatal or fatal error notice |
| `task_finished` | `status`, `summary`, `error`, `step_count`, `input_tokens`, `output_tokens`, `cost_usd` | Terminal event for the task |

## Heartbeat & Project Channel

- Heartbeat frame (every 20s): `{"v": 1, "type": "ping"}`
- Project channel (`WS /api/ws/projects/{project_id}`):
  - `task_status_changed`: `{"v": 1, "type": "task_status_changed", "ts": "...", "payload": {"task_id": "...", "status": "running"}}`
  - `files_changed`: `{"v": 1, "type": "files_changed", "ts": "...", "payload": {"path": "main.py", "kind": "modify"}}`
