import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createInitialTaskViewState, taskEventsReducer } from "../../realtime/reducer";
import { CodeSearchPanel } from "../CodeSearchPanel";
import { ContextMeterAndInspector } from "../ContextInspectorModal";
import { MemoryPanel } from "../MemoryPanel";

describe("Phase 7 reducer and components", () => {
  it("folds context_assembled and context_compacted events", () => {
    let state = createInitialTaskViewState("t1", "Search code", "fake/model");
    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 1,
        type: "context_assembled",
        ts: "2026-12-20T00:00:00Z",
        payload: {
          step: 1,
          total_tokens: 4200,
          available_budget: 120000,
          dropped_blocks: ["extra"],
        },
      },
    });
    expect(state.contextStats?.totalTokens).toBe(4200);
    expect(state.contextStats?.droppedBlocks).toEqual(["extra"]);

    state = taskEventsReducer(state, {
      type: "event",
      envelope: {
        v: 1,
        seq: 2,
        type: "context_compacted",
        ts: "2026-12-20T00:00:01Z",
        payload: { masked_tool_results: 5, deduped_files: 1 },
      },
    });
    expect(state.contextStats?.maskedToolResults).toBe(5);
  });

  it("renders ContextMeterAndInspector, CodeSearchPanel, and MemoryPanel", () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => [],
      }),
    );
    render(
      <div>
        <ContextMeterAndInspector
          taskId="t1"
          contextStats={{
            totalTokens: 2500,
            availableBudget: 10000,
            droppedBlocks: ["noise"],
            maskedToolResults: 2,
          }}
        />
        <CodeSearchPanel projectId="p1" />
        <MemoryPanel projectId="p1" />
      </div>,
    );
    expect(screen.getByText(/Context: 2,500 \/ 10,000/)).toBeInTheDocument();
    expect(screen.getByText("Code Search")).toBeInTheDocument();
    expect(screen.getByText(/Project Memory/)).toBeInTheDocument();

    fireEvent.click(screen.getByTitle("Open Context Inspector"));
    expect(screen.getByRole("dialog", { name: "Context Inspector" })).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
