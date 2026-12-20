import type {
  Approval,
  EventEnvelope,
  FileChange,
  PendingClarification,
  PlanStep,
  TaskStatus,
} from "../api/types";

export type ConnectionState = "idle" | "connecting" | "connected" | "reconnecting" | "disconnected";

export interface ToolCallItem {
  toolCallId: string;
  toolName: string;
  args: Record<string, unknown>;
  status: "running" | "succeeded" | "failed" | "awaiting_approval";
  durationMs?: number;
  contentPreview?: string;
  output?: string;
  commitSha?: string | null;
}

export interface TimelineStep {
  step: number;
  planStepId?: string;
  thoughtText: string;
  assistantText: string;
  toolCalls: ToolCallItem[];
}

export interface RouteInfo {
  intent: string;
  confidence: number;
  rationale: string;
}

export interface PlanHistoryItem {
  version: number;
  createdBy: string;
  trigger?: string;
  steps: PlanStep[];
}

export interface UserNoteItem {
  id: string;
  content: string;
  status: "pending" | "delivered";
}

export interface ResearchLogEntry {
  id: string;
  type: "search" | "fetch" | "extract" | "notes" | "flagged";
  title: string;
  detail: string;
  ts: string;
}

export interface BrowserState {
  active: boolean;
  sessionId: string | null;
  url: string;
  latestFrameB64: string | null;
  actions: { action: string; detail: string; ts: string }[];
}

export interface TerminalCommandEntry {
  toolCallId: string;
  step: number;
  command: string;
  chunks: string[];
  exitCode?: number;
  durationMs?: number;
  finished: boolean;
}

export interface PendingApprovalItem {
  approvalId: string;
  step: number;
  toolCallId: string;
  toolName: string;
  args: Record<string, unknown>;
  risk: string;
  reason: string;
}

export interface VerificationSummaryItem {
  runId: string;
  kind: string;
  command: string;
  status: string;
  summary: string;
  failureCount: number;
  flakySuspected: boolean;
}

export interface DebugAttemptItem {
  failureId: string;
  attemptNo: number;
  outcome: string;
  summary: string;
  rolledBack: boolean;
  hypothesis?: string;
}

export interface LiveProcessItem {
  name: string;
  command: string;
  status: "running" | "stopped";
  port?: number | null;
  exitCode?: number | null;
  logs: string[];
}

export interface FinalGateInfo {
  passed: boolean;
  newFailures: number;
  stillFailing: number;
  fixed: number;
  integrityFlags: number;
  selfReviewFindings: string[];
}

export interface TaskViewState {
  taskId: string | null;
  status: TaskStatus;
  goal: string;
  model: string;
  steps: TimelineStep[];
  terminalEntries: TerminalCommandEntry[];
  fileChanges: FileChange[];
  recentlyChangedFiles: Record<string, number>;
  pendingApproval: PendingApprovalItem | null;
  inputTokens: number;
  outputTokens: number;
  costUsd: number;
  budgetWarning: string | null;
  finalSummary: string | null;
  error: string | null;
  lastSeq: number;
  route: RouteInfo | null;
  planSteps: PlanStep[];
  planVersion: number;
  planHistory: PlanHistoryItem[];
  awaitingPlanApproval: boolean;
  activePlanStepId: string | null;
  pendingClarification: PendingClarification | null;
  userNotes: UserNoteItem[];
  researchLog: ResearchLogEntry[];
  sourcesCount: number;
  browser: BrowserState;
  verifications: VerificationSummaryItem[];
  debugAttempts: DebugAttemptItem[];
  processes: LiveProcessItem[];
  finalGate: FinalGateInfo | null;
  failureReport: Record<string, unknown> | null;
  contextStats: {
    totalTokens: number;
    availableBudget: number;
    droppedBlocks: string[];
    maskedToolResults: number;
  } | null;
}

export type TaskAction =
  | { type: "reset"; taskId: string | null; goal?: string; model?: string; status?: TaskStatus }
  | { type: "hydrate_approval"; approval: Approval }
  | { type: "hydrate_clarification"; clarification: PendingClarification }
  | { type: "hydrate_changes"; changes: FileChange[] }
  | { type: "event"; envelope: EventEnvelope };
