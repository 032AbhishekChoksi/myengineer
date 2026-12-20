import type { EventEnvelope, PlanStep } from "../api/types";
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
    route: null,
    planSteps: [],
    planVersion: 0,
    planHistory: [],
    awaitingPlanApproval: false,
    activePlanStepId: null,
    pendingClarification: null,
    userNotes: [],
    researchLog: [],
    sourcesCount: 0,
    browser: {
      active: false,
      sessionId: null,
      url: "",
      latestFrameB64: null,
      actions: [],
    },
    verifications: [],
    debugAttempts: [],
    processes: [],
    finalGate: null,
    failureReport: null,
    contextStats: null,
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
  if (env.seq > 0 && env.seq <= state.lastSeq) {
    return state;
  }

  const p = env.payload;
  const base: TaskViewState = {
    ...state,
    lastSeq: env.seq > 0 ? env.seq : state.lastSeq,
  };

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
        awaitingPlanApproval: false,
        pendingClarification: null,
      };

    case "route_decided":
      return {
        ...base,
        route: {
          intent: String(p.intent ?? "build"),
          confidence: Number(p.confidence ?? 1),
          rationale: String(p.rationale ?? ""),
        },
      };

    case "plan_created":
    case "plan_revised": {
      const steps = (p.steps as PlanStep[]) ?? [];
      const version = Number(p.version ?? state.planVersion + 1);
      const createdBy = String(p.created_by ?? "planner");
      const trigger = p.trigger ? String(p.trigger) : undefined;
      return {
        ...base,
        planSteps: steps,
        planVersion: version,
        awaitingPlanApproval: false,
        planHistory: [
          ...state.planHistory,
          { version, createdBy, trigger, steps },
        ],
      };
    }

    case "plan_approval_requested":
      return {
        ...base,
        awaitingPlanApproval: true,
      };

    case "step_started": {
      const sid = String(p.plan_step_id ?? "");
      return {
        ...base,
        activePlanStepId: sid,
        planSteps: state.planSteps.map((s) =>
          s.id === sid ? { ...s, status: "in_progress" } : s,
        ),
      };
    }

    case "step_finished": {
      const sid = String(p.plan_step_id ?? "");
      const st = (p.status as PlanStep["status"]) ?? "done";
      return {
        ...base,
        activePlanStepId: state.activePlanStepId === sid ? null : state.activePlanStepId,
        planSteps: state.planSteps.map((s) => (s.id === sid ? { ...s, status: st } : s)),
      };
    }

    case "clarification_requested":
      return {
        ...base,
        pendingClarification: {
          id: String(p.clarification_id ?? ""),
          task_id: state.taskId ?? "",
          question: String(p.question ?? ""),
          options_json: (p.options as string[]) ?? [],
          status: "pending",
        },
      };

    case "clarification_answered":
      return {
        ...base,
        pendingClarification: null,
      };

    case "user_note_queued":
      return {
        ...base,
        userNotes: [
          ...state.userNotes,
          {
            id: String(p.note_id ?? ""),
            content: String(p.content ?? ""),
            status: "pending",
          },
        ],
      };

    case "user_note_delivered": {
      const nid = String(p.note_id ?? "");
      return {
        ...base,
        userNotes: state.userNotes.map((n) =>
          n.id === nid ? { ...n, status: "delivered" } : n,
        ),
      };
    }

    case "search_started":
      return {
        ...base,
        researchLog: [
          ...state.researchLog,
          {
            id: `sr-${env.seq}`,
            type: "search",
            title: `Search (${String(p.provider ?? "")})`,
            detail: String(p.query ?? ""),
            ts: env.ts,
          },
        ],
      };

    case "search_results":
      return {
        ...base,
        researchLog: [
          ...state.researchLog,
          {
            id: `sres-${env.seq}`,
            type: "search",
            title: `Results: ${Number(p.result_count ?? 0)}${p.from_cache ? " (cached)" : ""}`,
            detail: String(p.query ?? ""),
            ts: env.ts,
          },
        ],
      };

    case "page_fetch_finished":
      return {
        ...base,
        researchLog: [
          ...state.researchLog,
          {
            id: `pf-${env.seq}`,
            type: "fetch",
            title: `Fetched ${String(p.method ?? "static")} (${Number(p.status ?? 0)})`,
            detail: String(p.url ?? ""),
            ts: env.ts,
          },
        ],
      };

    case "extraction_finished":
      return {
        ...base,
        researchLog: [
          ...state.researchLog,
          {
            id: `ex-${env.seq}`,
            type: "extract",
            title: String(p.title ?? "Extracted page"),
            detail: `${Number(p.word_count ?? 0)} words · quality ${Number(p.quality_score ?? 0).toFixed(2)}`,
            ts: env.ts,
          },
        ],
      };

    case "untrusted_content_flagged":
      return {
        ...base,
        researchLog: [
          ...state.researchLog,
          {
            id: `uf-${env.seq}`,
            type: "flagged",
            title: "Prompt-injection pattern flagged",
            detail: `${String(p.url ?? "")} (${((p.flags as string[]) ?? []).join(", ")})`,
            ts: env.ts,
          },
        ],
      };

    case "research_notes":
      return {
        ...base,
        researchLog: [
          ...state.researchLog,
          {
            id: `rn-${env.seq}`,
            type: "notes",
            title: `Research synthesized (confidence ${Number(p.confidence ?? 0).toFixed(2)})`,
            detail: String(p.question ?? ""),
            ts: env.ts,
          },
        ],
      };

    case "sources_updated":
      return {
        ...base,
        sourcesCount: Number(p.count ?? state.sourcesCount),
      };

    case "browser_session_started":
      return {
        ...base,
        browser: {
          ...state.browser,
          active: true,
          sessionId: String(p.session_id ?? ""),
        },
      };

    case "browser_frame":
      return {
        ...base,
        browser: {
          ...state.browser,
          active: true,
          sessionId: String(p.session_id ?? state.browser.sessionId ?? ""),
          url: String(p.url ?? state.browser.url),
          latestFrameB64: String(p.image_b64 ?? ""),
        },
      };

    case "browser_action":
      return {
        ...base,
        browser: {
          ...state.browser,
          actions: [
            ...state.browser.actions.slice(-49),
            {
              action: String(p.action ?? ""),
              detail: String(p.detail ?? ""),
              ts: env.ts,
            },
          ],
        },
      };

    case "browser_session_closed":
      return {
        ...base,
        browser: {
          ...state.browser,
          active: false,
        },
      };

    case "verification_started":
      return {
        ...base,
        verifications: [
          ...state.verifications,
          {
            runId: String(p.run_id ?? ""),
            kind: String(p.kind ?? "test"),
            command: String(p.command ?? ""),
            status: "running",
            summary: "Running...",
            failureCount: 0,
            flakySuspected: false,
          },
        ],
      };

    case "verification_finished": {
      const rid = String(p.run_id ?? "");
      return {
        ...base,
        verifications: state.verifications.map((v) =>
          v.runId === rid
            ? {
                ...v,
                status: String(p.status ?? "passed"),
                summary: String(p.summary ?? ""),
                failureCount: Number(p.failure_count ?? 0),
                flakySuspected: Boolean(p.flaky_suspected),
              }
            : v,
        ),
      };
    }

    case "fix_attempt_started":
      return {
        ...base,
        debugAttempts: [
          ...state.debugAttempts,
          {
            failureId: String(p.failure_id ?? ""),
            attemptNo: Number(p.attempt_no ?? 1),
            outcome: "running",
            summary: "Diagnosing & patching...",
            rolledBack: false,
          },
        ],
      };

    case "diagnosis_submitted": {
      const attNo = Number(p.attempt_no ?? 1);
      return {
        ...base,
        debugAttempts: state.debugAttempts.map((a) =>
          a.attemptNo === attNo
            ? { ...a, hypothesis: String(p.planned_change ?? p.chosen_hypothesis ?? "") }
            : a,
        ),
      };
    }

    case "fix_attempt_finished": {
      const attNo = Number(p.attempt_no ?? 1);
      return {
        ...base,
        debugAttempts: state.debugAttempts.map((a) =>
          a.attemptNo === attNo
            ? { ...a, outcome: String(p.outcome ?? ""), summary: String(p.summary ?? "") }
            : a,
        ),
      };
    }

    case "attempt_rolled_back": {
      const attNo = Number(p.attempt_no ?? 1);
      return {
        ...base,
        debugAttempts: state.debugAttempts.map((a) =>
          a.attemptNo === attNo ? { ...a, rolledBack: true } : a,
        ),
      };
    }

    case "process_started":
      return {
        ...base,
        processes: [
          ...state.processes,
          {
            name: String(p.name ?? ""),
            command: String(p.command ?? ""),
            status: "running",
            port: typeof p.port === "number" ? p.port : null,
            logs: [],
          },
        ],
      };

    case "process_log_delta": {
      const pname = String(p.name ?? "");
      const delta = String(p.delta ?? "");
      return {
        ...base,
        processes: state.processes.map((pr) =>
          pr.name === pname ? { ...pr, logs: [...pr.logs.slice(-199), delta] } : pr,
        ),
      };
    }

    case "process_stopped": {
      const pname = String(p.name ?? "");
      return {
        ...base,
        processes: state.processes.map((pr) =>
          pr.name === pname
            ? {
                ...pr,
                status: "stopped",
                exitCode: typeof p.exit_code === "number" ? p.exit_code : null,
              }
            : pr,
        ),
      };
    }

    case "final_gate_result":
      return {
        ...base,
        finalGate: {
          passed: Boolean(p.passed),
          newFailures: Number(p.new_failures ?? 0),
          stillFailing: Number(p.still_failing ?? 0),
          fixed: Number(p.fixed ?? 0),
          integrityFlags: Number(p.integrity_flags ?? 0),
          selfReviewFindings: state.finalGate?.selfReviewFindings ?? [],
        },
      };

    case "self_review_finished":
      return {
        ...base,
        finalGate: {
          passed: state.finalGate?.passed ?? true,
          newFailures: state.finalGate?.newFailures ?? 0,
          stillFailing: state.finalGate?.stillFailing ?? 0,
          fixed: state.finalGate?.fixed ?? 0,
          integrityFlags: state.finalGate?.integrityFlags ?? 0,
          selfReviewFindings: Array.isArray(p.findings)
            ? p.findings.map((f) => String(f))
            : [],
        },
      };

    case "failure_report_created":
      return {
        ...base,
        failureReport: p,
      };

    case "context_assembled":
      return {
        ...base,
        contextStats: {
          totalTokens: Number(p.total_tokens ?? 0),
          availableBudget: Number(p.available_budget ?? 0),
          droppedBlocks: Array.isArray(p.dropped_blocks)
            ? p.dropped_blocks.map((x) => String(x))
            : [],
          maskedToolResults: state.contextStats?.maskedToolResults ?? 0,
        },
      };

    case "context_compacted":
      return {
        ...base,
        contextStats: {
          totalTokens: state.contextStats?.totalTokens ?? 0,
          availableBudget: state.contextStats?.availableBudget ?? 0,
          droppedBlocks: state.contextStats?.droppedBlocks ?? [],
          maskedToolResults: Number(p.masked_tool_results ?? 0),
        },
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
    case "hydrate_clarification":
      if (action.clarification.status !== "pending") return state;
      return {
        ...state,
        pendingClarification: action.clarification,
      };
    case "hydrate_changes":
      return { ...state, fileChanges: action.changes };
    case "event":
      return applyEvent(state, action.envelope);
  }
}
