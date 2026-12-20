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

### Phase 4 Events (Router, Planner, Steps, Follow-Ups)

| Type | Key `payload` Fields | Notes |
| --- | --- | --- |
| `agent_started` | `agent`, `role`, `prompt_version` | Emitted when `RouterAgent`, `PlannerAgent`, `SummarizerAgent`, or `Researcher` starts |
| `agent_finished` | `agent`, `prompt_version`, `input_tokens`, `output_tokens`, `cost_usd`, `success`, `error` | Emitted when an agent completes or fails |
| `route_decided` | `intent`, `confidence`, `requires_plan`, `needs_research`, `needs_clarification`, `tool_allowlist`, `rationale` | Intent classification result |
| `plan_created` | `version`, `goal`, `steps`, `created_by` | Initial validated plan |
| `plan_revised` | `version`, `trigger`, `steps`, `created_by` | Replanned or user-edited plan version |
| `plan_approval_requested` | `version` | Pauses task in `awaiting_plan_approval` |
| `step_started` | `plan_step_id`, `title`, `kind` | Begins executing a plan step |
| `step_finished` | `plan_step_id`, `status`, `summary`, `error`, `duration_ms` | Marks step `done`, `failed`, or `skipped` |
| `clarification_requested` | `clarification_id`, `question`, `options` | Pauses task in `waiting_user` |
| `clarification_answered` | `clarification_id`, `answer` | Resumes task with user's answer |
| `user_note_queued` | `note_id`, `content` | Mid-task user message queued |
| `user_note_delivered` | `note_id`, `content` | Delivered to executor at next step boundary |
| `project_brief_updated` | `project_id`, `brief_text` | Rolling `ProjectBrief` updated after task completion |

### Phase 5 Events (Web Research & Browser Worker)

| Type | Key `payload` Fields | Notes |
| --- | --- | --- |
| `search_started` | `query`, `provider` | Outbound search query initiated |
| `search_results` | `query`, `provider`, `result_count`, `from_cache`, `results` | Canonicalized & deduplicated search hits |
| `page_fetch_started` | `url`, `method` (`static`\|`browser`) | Fetch initiated through `SafeFetcher` or `BrowserService` |
| `page_fetch_finished` | `url`, `status`, `from_cache`, `method`, `error` | Fetch outcome |
| `extraction_finished` | `source_id`, `url`, `title`, `word_count`, `quality_score`, `chunk_count` | HTML/PDF extracted & chunked |
| `untrusted_content_flagged` | `source_id`, `url`, `flags` | Heuristic prompt-injection or exfiltration pattern detected |
| `research_started` | `question`, `depth` | Researcher sub-flow started |
| `research_notes` | `note_id`, `question`, `confidence`, `unsupported_claims_removed`, `notes` | Synthesized & citation-validated notes |
| `sources_updated` | `count` | Signals UI to refresh the task's `SourcesPanel` |
| `browser_session_started` | `session_id` | Ephemeral Playwright context opened |
| `browser_frame` | `session_id`, `url`, `image_b64` | **Ephemeral (`seq: 0`)**: throttled (~2 fps) JPEG frame, not persisted in `events` table; latest frame cached in memory for replay |
| `browser_action` | `session_id`, `action`, `detail` | Click/type/scroll/open log entry |
| `browser_session_closed` | `session_id`, `reason` | Browser context closed or killed |

### Example Phase 4/5 Frames

```json
{
  "v": 1,
  "seq": 4,
  "type": "route_decided",
  "ts": "2026-12-20T10:00:01.000000Z",
  "payload": {
    "intent": "add_feature",
    "confidence": 0.94,
    "requires_plan": true,
    "needs_research": false,
    "needs_clarification": false,
    "tool_allowlist": ["list_dir", "read_file", "write_file", "edit_file", "grep", "run_command", "complete_step", "propose_plan_change", "ask_user"],
    "rationale": "Existing workspace with request to add authentication"
  }
}
```

```json
{
  "v": 1,
  "seq": 0,
  "type": "browser_frame",
  "ts": "2026-12-20T10:05:12.500000Z",
  "payload": {
    "session_id": "sess_123",
    "url": "https://docs.example.org/guide",
    "image_b64": "/9j/4AAQSkZJRgABAQAAAQ..."
  }
}
```

## Heartbeat & Project Channel

- Heartbeat frame (every 20s): `{"v": 1, "type": "ping"}`
- Project channel (`WS /api/ws/projects/{project_id}`):
  - `task_status_changed`: `{"v": 1, "type": "task_status_changed", "ts": "...", "payload": {"task_id": "...", "status": "running"}}`
  - `files_changed`: `{"v": 1, "type": "files_changed", "ts": "...", "payload": {"path": "main.py", "kind": "modify"}}`

### Phase 6 Events (Verification, Debug Loop, Processes)

| Type | Key `payload` Fields | Notes |
| --- | --- | --- |
| `profile_detected` | `languages`, `test_framework`, `confidence` | Workspace build/test profile detected |
| `baseline_started` / `baseline_finished` | `commit_sha`, `partial`, `failure_count`, `summary` | Pre-edit verification baseline |
| `verification_started` / `verification_finished` | `run_id`, `kind`, `command`, `status`, `summary`, `failure_count`, `flaky_suspected`, `environment_issue` | Structured verification run |
| `verification_output_delta` | `run_id`, `stream`, `delta` | Live output chunk from verification |
| `debug_loop_started` | `failure_id`, `failure_name`, `max_attempts` | Bounded debug loop entered |
| `diagnosis_submitted` | `attempt_no`, `chosen_hypothesis`, `planned_change`, `risk` | Required before patching in debug mode |
| `fix_attempt_started` / `fix_attempt_finished` | `failure_id`, `attempt_no`, `outcome`, `summary` | Per-attempt outcome (`fixed`, `partial`, `rejected`, `worse`, `no_change`) |
| `attempt_rolled_back` | `attempt_no`, `commit_sha`, `reason` | Git reset after failed attempt |
| `integrity_flag_raised` | `flag_id`, `kind`, `file`, `detail` | Test-tampering or lint-suppression warning |
| `regression_detected` / `flaky_test_detected` | `new_failure_count`, `names` / `run_id`, `command`, `failure_names` | Baseline comparison or retry flakiness |
| `process_started` / `process_log_delta` / `process_stopped` | `name`, `command`, `port`, `delta`, `exit_code` | Background server process lifecycle |
| `failure_report_created` | `failure_id`, `attempts_used`, `summary` | Debug exhaustion escalation report |
| `final_gate_result` / `self_review_finished` | `passed`, `new_failures`, `still_failing`, `fixed`, `integrity_flags` / `findings`, `approved` | Final verification gate & advisory review |

### Phase 7 Events (Context Engine & Memory)

| Type | Key `payload` Fields | Notes |
| --- | --- | --- |
| `index_started` / `index_progress` / `index_finished` / `index_error` | `project_id`, `files_done`, `files_total`, `embedding_model`, `message` | Background/manual code indexing |
| `context_assembled` / `context_compacted` | `step`, `total_tokens`, `available_budget`, `dropped_blocks`, `masked_tool_results`, `deduped_files` | Token-budgeted context assembly |
| `summary_updated` | `version`, `covers_through_message_id` | Rolling conversation summary |
| `memory_proposed` / `memory_updated` | `entry_id`, `kind`, `text`, `status` | ProjectMemory v2 entry updates |
| `pin_changed` | `path`, `action` | Context pin added or removed |
