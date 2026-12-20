import type { EventEnvelope } from "../api/types";
import type { TaskAction, TaskViewState, TimelineStep } from "./types";

const MAX_TIMELINE_STEPS = 500;
const MAX_TERMINAL_CHUNKS = 2000;

export function createInitialTaskViewState(
  taskId: string | null = null,
  goal = "",
  model = "",
): TaskViewState {
  return {
    taskId,
    status: "queued",
    goal,
    model,
    steps: [],
    terminalEntries: [],
    fileChanges: [],
    recentlyChangedFiles: {},
    pendingApproval: null,
    inputTokens: 0,
    outputTokens: 0,
    costUsd: 0,
    budgetWarning: null,
    finalSummary: null,
    error: null,
    lastSeq: 0,
  };
}

function getOrCreateStep(steps: TimelineStep[], stepNum: number): { next: TimelineStep[]; idx: number } {
  const idx = steps.findIndex((s) => s.step === stepNum);
  if (idx !== -1) {
    return { next: steps.slice(), idx };
  }
  const created: TimelineStep = {
    step: stepNum,
    thoughtText: "",
    assistantText: "",
    toolCalls: [],
  };
  const next = [...steps, created];
  if (next.length > MAX_TIMELINE_STEPS) {
    next.splice(0, next.length - MAX_TIMELINE_STEPS);
  }
  return { next, idx: next.length - 1 };
}

function applyEvent(state: TaskViewState, env: EventEnvelope): TaskViewState {
  if (env.seq <= state.lastSeq) {
    return state;
  }

  const p = env.payload;
  const base: TaskViewState = { ...state, lastSeq: env.seq };

  switch (env.type) {
    case "task_started":
      return {
        ...base,
        status: "running",
        goal: String(p.goal ?? state.goal),
        model: String(p.model ?? state.model),
      };

    case "thought_delta": {
      const stepNum = Number(p.step ?? 1);
      const delta = String(p.delta ?? "");
      const { next, idx } = getOrCreateStep(state.steps, stepNum);
      next[idx] = { ...next[idx], thoughtText: next[idx].thoughtText + delta };
      return { ...base, steps: next };
    }

    case "assistant_message": {
      const stepNum = Number(p.step ?? 1);
      const content = String(p.content ?? "");
      const { next, idx } = getOrCreateStep(state.steps, stepNum);
      next[idx] = { ...next[idx], assistantText: content };
      return { ...base, steps: next };
    }

    case "tool_call_started": {
      const stepNum = Number(p.step ?? 1);
      const toolCallId = String(p.tool_call_id ?? "");
      const toolName = String(p.tool_name ?? "");
      const args = (p.args as Record<string, unknown>) ?? {};
      const { next, idx } = getOrCreateStep(state.steps, stepNum);
      const existingIdx = next[idx].toolCalls.findIndex((t) => t.toolCallId === toolCallId);
      const toolCalls = next[idx].toolCalls.slice();
      if (existingIdx === -1) {
        toolCalls.push({ toolCallId, toolName, args, status: "running" });
      } else {
        toolCalls[existingIdx] = { ...toolCalls[existingIdx], status: "running", args };
      }
      next[idx] = { ...next[idx], toolCalls };

      let terminalEntries = state.terminalEntries;
      if (toolName === "run_command") {
        const command = String(args.command ?? "");
        terminalEntries = [
          ...state.terminalEntries,
          { toolCallId, step: stepNum, command, chunks: [], finished: false },
        ];
      }
      return { ...base, steps: next, terminalEntries };
    }

    case "tool_output_delta": {
      const stepNum = Number(p.step ?? 1);
      const toolCallId = String(p.tool_call_id ?? "");
      const delta = String(p.delta ?? "");

      const { next, idx } = getOrCreateStep(state.steps, stepNum);
      const toolCalls = next[idx].toolCalls.map((t) =>
        t.toolCallId === toolCallId ? { ...t, output: (t.output ?? "") + delta } : t,
      );
      next[idx] = { ...next[idx], toolCalls };

      let foundTerm = false;
      const terminalEntries = state.terminalEntries.map((entry) => {
        if (entry.toolCallId !== toolCallId) return entry;
        foundTerm = true;
        const chunks = [...entry.chunks, delta];
        if (chunks.length > MAX_TERMINAL_CHUNKS) {
          chunks.splice(0, chunks.length - MAX_TERMINAL_CHUNKS);
        }
        return { ...entry, chunks };
      });
      if (!foundTerm) {
        terminalEntries.push({
          toolCallId,
          step: stepNum,
          command: "",
          chunks: [delta],
          finished: false,
        });
      }
      return { ...base, steps: next, terminalEntries };
    }

    case "tool_call_finished": {
      const stepNum = Number(p.step ?? 1);
      const toolCallId = String(p.tool_call_id ?? "");
      const isError = Boolean(p.is_error);
      const durationMs = Number(p.duration_ms ?? 0);
      const contentPreview = String(p.content_preview ?? "");
      const commitSha = (p.commit_sha as string | null) ?? null;

      const { next, idx } = getOrCreateStep(state.steps, stepNum);
      const toolCalls = next[idx].toolCalls.map((t) =>
        t.toolCallId === toolCallId
          ? {
              ...t,
              status: isError ? ("failed" as const) : ("succeeded" as const),
              durationMs,
              contentPreview,
              commitSha,
            }
          : t,
      );
      next[idx] = { ...next[idx], toolCalls };

      const terminalEntries = state.terminalEntries.map((entry) =>
        entry.toolCallId === toolCallId
          ? { ...entry, finished: true, durationMs, exitCode: isError ? 1 : 0 }
          : entry,
      );
      return { ...base, steps: next, terminalEntries };
    }

    case "file_changed": {
      const stepNum = Number(p.step ?? 0);
      const path = String(p.path ?? "");
      const kind = (p.kind as "create" | "modify" | "delete") ?? "modify";
      const diffText = String(p.diff_text ?? "");
      const change = {
        id: `${env.seq}-${path}`,
        task_id: state.taskId ?? "",
        step: stepNum,
        path,
        kind,
        diff_text: diffText,
        created_at: env.ts,
      };
      return {
        ...base,
        fileChanges: [...state.fileChanges, change],
        recentlyChangedFiles: {
          ...state.recentlyChangedFiles,
          [path]: Date.now(),
        },
      };
    }

    case "approval_requested": {
      const stepNum = Number(p.step ?? 1);
      const approvalId = String(p.approval_id ?? "");
      const toolCallId = String(p.tool_call_id ?? "");
      const toolName = String(p.tool_name ?? "");
      const args = (p.args as Record<string, unknown>) ?? {};
      const risk = String(p.risk ?? "dangerous");
      const reason = String(p.reason ?? "");

      const { next, idx } = getOrCreateStep(state.steps, stepNum);
      const existingIdx = next[idx].toolCalls.findIndex((t) => t.toolCallId === toolCallId);
      const toolCalls = next[idx].toolCalls.slice();
      if (existingIdx === -1) {
        toolCalls.push({ toolCallId, toolName, args, status: "awaiting_approval" });
      } else {
        toolCalls[existingIdx] = { ...toolCalls[existingIdx], status: "awaiting_approval" };
      }
      next[idx] = { ...next[idx], toolCalls };

      return {
        ...base,
        status: "waiting_approval",
        steps: next,
        pendingApproval: { approvalId, step: stepNum, toolCallId, toolName, args, risk, reason },
      };
    }

    case "approval_resolved": {
      const decision = String(p.decision ?? "denied");
      return {
        ...base,
        status: "running",
        pendingApproval:
          state.pendingApproval && state.pendingApproval.approvalId === String(p.approval_id ?? "")
            ? null
            : state.pendingApproval,
        error: decision === "expired" ? "Approval request expired" : state.error,
      };
    }

    case "usage_update":
      return {
        ...base,
        inputTokens: Number(p.total_input_tokens ?? state.inputTokens),
        outputTokens: Number(p.total_output_tokens ?? state.outputTokens),
        costUsd: Number(p.cost_usd ?? state.costUsd),
      };

    case "budget_warning":
      return {
        ...base,
        budgetWarning: String(p.message ?? "Approaching budget limit"),
      };

    case "error":
      return {
        ...base,
        error: String(p.message ?? "Task error"),
      };

    case "task_finished":
      return {
        ...base,
        status: (p.status as TaskViewState["status"]) ?? "completed",
        finalSummary: (p.summary as string | null) ?? state.finalSummary,
        error: (p.error as string | null) ?? state.error,
        inputTokens: Number(p.input_tokens ?? state.inputTokens),
        outputTokens: Number(p.output_tokens ?? state.outputTokens),
        costUsd: Number(p.cost_usd ?? state.costUsd),
        pendingApproval: null,
      };

    default:
      return base;
  }
}

export function taskEventsReducer(state: TaskViewState, action: TaskAction): TaskViewState {
  switch (action.type) {
    case "reset":
      return {
        ...createInitialTaskViewState(action.taskId, action.goal ?? "", action.model ?? ""),
        status: action.status ?? "queued",
      };
    case "hydrate_approval":
      if (action.approval.status !== "pending") return state;
      return {
        ...state,
        pendingApproval: {
          approvalId: action.approval.id,
          step: state.steps[state.steps.length - 1]?.step ?? 1,
          toolCallId: action.approval.tool_call_id,
          toolName: action.approval.tool_name,
          args: action.approval.args_json,
          risk: "dangerous",
          reason: "Awaiting user approval",
        },
      };
    case "hydrate_changes":
      return { ...state, fileChanges: action.changes };
    case "event":
      return applyEvent(state, action.envelope);
  }
}
