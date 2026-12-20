import { describe, expect, it } from "vitest";
import type { EventEnvelope } from "../../api/types";
import { createInitialTaskViewState, taskEventsReducer } from "../reducer";

function makeEnv(seq: number, type: string, payload: Record<string, unknown>): EventEnvelope {
  return { v: 1, seq, type, ts: "2026-12-20T00:00:00Z", payload };
}

describe("taskEventsReducer", () => {
  it("folds lifecycle, tool calls, terminal output, file changes, and approvals without dupes", () => {
    let state = createInitialTaskViewState("t1", "Build app", "fake/fake-coding");
    const events: EventEnvelope[] = [
      makeEnv(1, "task_started", { goal: "Build app", model: "fake/fake-coding" }),
      makeEnv(2, "thought_delta", { step: 1, delta: "Step 1 " }),
      makeEnv(3, "thought_delta", { step: 1, delta: "thought" }),
      // Duplicate seq=3 should be ignored
      makeEnv(3, "thought_delta", { step: 1, delta: " DUPLICATE" }),
      makeEnv(4, "tool_call_started", {
        step: 1,
        tool_call_id: "tc1",
        tool_name: "run_command",
        args: { command: "echo hi" },
      }),
      makeEnv(5, "tool_output_delta", {
        step: 1,
        tool_call_id: "tc1",
        stream: "stdout",
        delta: "hi\n",
      }),
      makeEnv(6, "approval_requested", {
        step: 1,
        approval_id: "ap1",
        tool_call_id: "tc2",
        tool_name: "delete_path",
        args: { path: "old.txt" },
        risk: "dangerous",
        reason: "Requires approval",
      }),
      makeEnv(7, "approval_resolved", {
        step: 1,
        approval_id: "ap1",
        tool_call_id: "tc2",
        decision: "approved",
      }),
      makeEnv(8, "file_changed", {
        step: 1,
        path: "main.py",
        kind: "create",
        diff_text: "+print(1)",
      }),
      makeEnv(9, "tool_call_finished", {
        step: 1,
        tool_call_id: "tc1",
        tool_name: "run_command",
        is_error: false,
        duration_ms: 42,
      }),
      makeEnv(10, "task_finished", {
        status: "completed",
        summary: "All done",
        input_tokens: 100,
        output_tokens: 50,
        cost_usd: 0.002,
      }),
    ];

    for (const ev of events) {
      state = taskEventsReducer(state, { type: "event", envelope: ev });
    }

    expect(state.lastSeq).toBe(10);
    expect(state.status).toBe("completed");
    expect(state.steps[0].thoughtText).toBe("Step 1 thought");
    expect(state.terminalEntries[0].chunks).toEqual(["hi\n"]);
    expect(state.terminalEntries[0].finished).toBe(true);
    expect(state.fileChanges).toHaveLength(1);
    expect(state.pendingApproval).toBeNull();
    expect(state.finalSummary).toBe("All done");
    expect(state.inputTokens).toBe(100);
  });

  it("handles 10,000 events within performance budget", () => {
    let state = createInitialTaskViewState("t-perf");
    const t0 = performance.now();
    for (let i = 1; i <= 10_000; i++) {
      state = taskEventsReducer(state, {
        type: "event",
        envelope: makeEnv(i, "thought_delta", { step: Math.ceil(i / 50), delta: "x" }),
      });
    }
    const elapsedMs = performance.now() - t0;
    expect(state.lastSeq).toBe(10_000);
    expect(state.steps.length).toBeLessThanOrEqual(500);
    expect(elapsedMs).toBeLessThan(2000);
  });
});
