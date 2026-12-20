import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createInitialTaskViewState } from "../../realtime/reducer";
import { AgentTimeline } from "../AgentTimeline";
import { ApprovalBanner } from "../ApprovalBanner";
import { TerminalPanel } from "../TerminalPanel";

describe("Phase 3 UI components", () => {
  it("renders AgentTimeline steps, tool calls, and submits goal", () => {
    const onStartTask = vi.fn().mockResolvedValue(undefined);
    const state = {
      ...createInitialTaskViewState("t1", "Create primes script", "fake/fake-coding"),
      status: "completed" as const,
      steps: [
        {
          step: 1,
          thoughtText: "Writing script",
          assistantText: "",
          toolCalls: [
            {
              toolCallId: "tc1",
              toolName: "write_file",
              args: { path: "primes.py" },
              status: "succeeded" as const,
              durationMs: 15,
              contentPreview: "Created primes.py",
            },
          ],
        },
      ],
      finalSummary: "Done",
    };

    render(
      <AgentTimeline
        taskState={state}
        models={[
          {
            id: "fake/fake-coding",
            provider: "fake",
            model_name: "fake-coding",
            display_name: "Fake Coding",
            context_window: 128000,
            input_cost_per_1m: 0,
            output_cost_per_1m: 0,
            supports_json_schema: true,
            available: true,
          },
        ]}
        selectedModel="fake/fake-coding"
        onSelectModel={vi.fn()}
        onStartTask={onStartTask}
        isProjectRunning={false}
        disabled={false}
      />,
    );

    expect(screen.getByText("Create primes script")).toBeInTheDocument();
    expect(screen.getByText("Step 1")).toBeInTheDocument();
    expect(screen.getByText("write_file")).toBeInTheDocument();
    expect(screen.getByText("Done")).toBeInTheDocument();

    const input = screen.getByLabelText("Task goal");
    fireEvent.change(input, { target: { value: "Run tests" } });
    fireEvent.click(screen.getByRole("button", { name: /run task/i }));
    expect(onStartTask).toHaveBeenCalledWith("Run tests", { max_steps: 40 });
  });

  it("renders ApprovalBanner and invokes approve/deny callbacks", () => {
    const onDecide = vi.fn().mockResolvedValue(undefined);
    render(
      <ApprovalBanner
        approval={{
          approvalId: "ap1",
          step: 1,
          toolCallId: "tc1",
          toolName: "run_command",
          args: { command: "rm -rf build/" },
          risk: "dangerous",
          reason: "Recursive deletion requires approval",
        }}
        onDecide={onDecide}
      />,
    );

    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText("rm -rf build/")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Approval reason"), {
      target: { value: "Looks safe" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecide).toHaveBeenCalledWith("approve", "Looks safe");
  });

  it("renders TerminalPanel header and command count", () => {
    render(
      <TerminalPanel
        entries={[
          {
            toolCallId: "tc1",
            step: 1,
            command: "pytest -q",
            chunks: ["1 passed\n"],
            finished: true,
          },
        ]}
      />,
    );

    expect(screen.getByText("Sandbox Terminal (read-only)")).toBeInTheDocument();
    expect(screen.getByText("(1 commands)")).toBeInTheDocument();
  });
});
