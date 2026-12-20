import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { createInitialTaskViewState, taskEventsReducer } from "../../realtime/reducer";
import { FinalGateCard } from "../FinalGateCard";
import { ProcessesPanel } from "../ProcessesPanel";

describe("Phase 6 reducer and components", () => {
  it("folds verification, debug attempt, process, and final gate events", () => {
    let state = createInitialTaskViewState("t1", "Fix bug", "fake/model");
    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 1,
        type: "verification_started",
        ts: "2026-12-20T00:00:00Z",
        payload: { run_id: "r1", kind: "test", command: "pytest -q" },
      },
    });
    expect(state.verifications[0].status).toBe("running");

    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 2,
        type: "verification_finished",
        ts: "2026-12-20T00:00:01Z",
        payload: {
          run_id: "r1",
          kind: "test",
          status: "failed",
          summary: "1 failed",
          failure_count: 1,
          flaky_suspected: false,
        },
      },
    });
    expect(state.verifications[0].status).toBe("failed");

    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 3,
        type: "fix_attempt_started",
        ts: "2026-12-20T00:00:02Z",
        payload: { failure_id: "f1", attempt_no: 1 },
      },
    });
    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 4,
        type: "attempt_rolled_back",
        ts: "2026-12-20T00:00:03Z",
        payload: { attempt_no: 1 },
      },
    });
    expect(state.debugAttempts[0].rolledBack).toBe(true);

    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 5,
        type: "process_started",
        ts: "2026-12-20T00:00:04Z",
        payload: { name: "web", command: "uvicorn app:app", port: 8080 },
      },
    });
    expect(state.processes[0].port).toBe(8080);

    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 6,
        type: "final_gate_result",
        ts: "2026-12-20T00:00:05Z",
        payload: { passed: true, fixed: 1, still_failing: 0, new_failures: 0, integrity_flags: 0 },
      },
    });
    expect(state.finalGate?.passed).toBe(true);
  });

  it("renders FinalGateCard and ProcessesPanel", () => {
    render(
      <div>
        <FinalGateCard
          finalGate={{
            passed: false,
            newFailures: 1,
            stillFailing: 0,
            fixed: 0,
            integrityFlags: 1,
            selfReviewFindings: ["Leftover debug print in calc.py"],
          }}
          failureReport={{ summary: "Exhausted 4 attempts" }}
        />
        <ProcessesPanel
          taskId="t1"
          processes={[
            {
              name: "api",
              command: "python -m http.server",
              status: "running",
              port: 8000,
              logs: ["Serving HTTP\n"],
            },
          ]}
        />
      </div>,
    );
    expect(screen.getByText(/ISSUES DETECTED/)).toBeInTheDocument();
    expect(screen.getByText(/Leftover debug print/)).toBeInTheDocument();
    expect(screen.getByText(/Exhausted 4 attempts/)).toBeInTheDocument();
    expect(screen.getByText(/port :8000/)).toBeInTheDocument();
  });
});
