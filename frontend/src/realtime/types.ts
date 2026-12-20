import type { Approval, EventEnvelope, FileChange, TaskStatus } from "../api/types";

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
  thoughtText: string;
  assistantText: string;
  toolCalls: ToolCallItem[];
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
}

export type TaskAction =
  | { type: "reset"; taskId: string | null; goal?: string; model?: string; status?: TaskStatus }
  | { type: "hydrate_approval"; approval: Approval }
  | { type: "hydrate_changes"; changes: FileChange[] }
  | { type: "event"; envelope: EventEnvelope };
