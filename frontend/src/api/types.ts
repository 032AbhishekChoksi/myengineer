export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    request_id: string;
  };
}

export interface Project {
  id: string;
  name: string;
  description: string;
  workspace_path: string;
  settings_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ProjectCreate {
  name: string;
  description?: string;
}

export type MessageRole = "user" | "assistant" | "system";

export interface Message {
  id: string;
  project_id: string;
  role: MessageRole;
  content: string;
  model: string | null;
  is_partial: boolean;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: number | null;
  created_at: string;
}

export interface MessagePage {
  items: Message[];
  next_cursor: string | null;
  has_more: boolean;
}

export interface MessageCreate {
  role?: MessageRole;
  content: string;
  model?: string | null;
}

export interface HealthStatus {
  status: string;
  database: string;
}

export interface ModelInfo {
  id: string;
  provider: string;
  model_name: string;
  display_name: string;
  context_window: number;
  input_cost_per_1m: number;
  output_cost_per_1m: number;
  supports_json_schema: boolean;
  available: boolean;
}

export interface ProviderStatus {
  provider: string;
  display_name: string;
  requires_api_key: boolean;
  configured: boolean;
  source: string;
  masked_key: string | null;
  base_url: string | null;
}

export interface ProviderTestResult {
  provider: string;
  ok: boolean;
  error: string | null;
}

export interface ModelRoleConfig {
  default: string | null;
  fallbacks: string[];
}

export interface ModelRolesPayload {
  roles: Record<string, ModelRoleConfig>;
}

export interface StreamUsage {
  input_tokens: number;
  output_tokens: number;
  total: number;
  cost_usd: number | null;
  estimated: boolean;
}

export interface UsageBreakdownItem {
  date: string;
  provider: string;
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
}

export interface UsageSummary {
  total_calls: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  breakdown: UsageBreakdownItem[];
}

export type TaskStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface TaskBudgets {
  max_steps?: number;
  max_tokens?: number | null;
  max_cost_usd?: number | null;
  max_wall_clock_s?: number | null;
  max_consecutive_errors?: number;
}

export interface TaskCreate {
  goal: string;
  model?: string | null;
  budgets?: TaskBudgets | null;
  orchestrated?: boolean;
  forced_intent?: string | null;
  parent_task_id?: string | null;
}

export interface Approval {
  id: string;
  task_id: string;
  tool_call_id: string;
  tool_name: string;
  args_json: Record<string, unknown>;
  status: "pending" | "approved" | "denied" | "expired";
  decided_at: string | null;
  reason: string | null;
  created_at: string;
}

export interface Task {
  id: string;
  project_id: string;
  goal: string;
  status: TaskStatus;
  model: string;
  started_at: string | null;
  ended_at: string | null;
  step_count: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  final_summary: string | null;
  error: string | null;
  intent?: string | null;
  state?: string;
  plan_version?: number;
  parent_task_id?: string | null;
  route_json?: Record<string, unknown> | null;
  created_at: string;
  pending_approvals?: Approval[];
  pending_clarifications?: PendingClarification[];
}

export interface TaskPage {
  items: Task[];
  total: number;
  limit: number;
  offset: number;
}

export interface FileChange {
  id: string;
  task_id: string;
  step: number;
  path: string;
  kind: "create" | "modify" | "delete";
  diff_text: string;
  created_at: string;
}

export interface RollbackResponse {
  task_id: string;
  to_step: number;
  commit_sha: string;
}

export interface FileTreeNode {
  id: string;
  name: string;
  path: string;
  is_dir: boolean;
  size: number | null;
  children: FileTreeNode[] | null;
}

export interface FileContent {
  path: string;
  content: string;
  etag: string;
  truncated: boolean;
  size_bytes: number;
}

export interface EventEnvelope {
  v: number;
  seq: number;
  type: string;
  ts: string;
  payload: Record<string, unknown>;
}

export type PlanStepKind = "research" | "implement" | "verify" | "explain";
export type PlanStepComplexity = "low" | "medium" | "high";
export type PlanStepStatus =
  | "pending"
  | "in_progress"
  | "done"
  | "failed"
  | "skipped"
  | "blocked";

export interface PlanStep {
  id: string;
  title: string;
  description: string;
  kind: PlanStepKind;
  acceptance_criteria: string[];
  depends_on: string[];
  complexity: PlanStepComplexity;
  status: PlanStepStatus;
}

export interface PlanVersion {
  id: string;
  task_id: string;
  version: number;
  goal: string;
  plan_json: {
    goal: string;
    assumptions: string[];
    open_questions: string[];
    steps: PlanStep[];
    tech_choices: Record<string, string>;
  };
  created_by: string;
  created_at: string;
}

export interface PlanStepState {
  step_id: string;
  status: PlanStepStatus;
  started_at: string | null;
  ended_at: string | null;
  summary: string | null;
  attempts: number;
  tokens: number;
  cost_usd: number;
  error: string | null;
}

export interface TaskPlanPayload {
  current: PlanVersion | null;
  step_states: PlanStepState[];
  history: PlanVersion[];
}

export interface PendingClarification {
  id: string;
  task_id: string;
  question: string;
  options_json: string[];
  status: string;
}

export interface ProjectProfile {
  languages: string[];
  package_managers: string[];
  commands: Record<string, { command: string; cwd: string; timeout_s: number }[]>;
  test_framework: string | null;
  entrypoints: string[];
  confidence: number;
  evidence: string[];
}

export interface VerificationFailure {
  id: string;
  name: string;
  file: string | null;
  line: number | null;
  message: string;
  exception_type: string | null;
  stack: { file: string; line: number | null; function: string | null; in_workspace: boolean }[];
  snippet: string | null;
  category: string;
}

export interface VerificationRunItem {
  id: string;
  step_id?: string | null;
  kind: string;
  command: string;
  status: string;
  exit_code: number | null;
  duration_ms: number;
  summary: string;
  failures: VerificationFailure[];
  created_at: string;
}

export interface FixAttemptItem {
  id: string;
  failure_id: string;
  attempt_no: number;
  diagnosis: Record<string, unknown>;
  diff_text: string;
  diff_hash: string;
  outcome: string;
  rolled_back: boolean;
  commit_sha: string | null;
  tokens: number;
  cost_usd: number;
  created_at: string;
}

export interface IntegrityFlagItem {
  id: string;
  kind: string;
  file_path: string;
  detail: string;
  status: string;
  reason: string | null;
  created_at: string;
}

export interface ProcessRecordItem {
  id: string;
  name: string;
  command: string;
  status: string;
  port: number | null;
  exit_code: number | null;
  started_at: string;
}

export interface IndexStatusItem {
  state: "idle" | "indexing" | "error" | "cancelled";
  files_total: number;
  files_done: number;
  last_error: string | null;
  embedding_model: string;
  stale_files: number;
}

export interface CodeSearchHit {
  path: string;
  start_line: number;
  end_line: number;
  text: string;
  score: number;
  reason: string;
}

export interface PinItem {
  id: string;
  path: string;
  start_line: number | null;
  end_line: number | null;
  task_id: string | null;
}

export interface MemoryEntryItem {
  id: string;
  kind: string;
  text: string;
  provenance: Record<string, unknown>;
  confidence: number;
  status: string;
  created_at: string;
}

export interface ContextSnapshotItem {
  id: string;
  step: number;
  llm_call_id: string;
  report: {
    context_window: number;
    available_budget: number;
    total_tokens: number;
    masked_tool_results: number;
    deduped_files: number;
    blocks: {
      name: string;
      original_tokens: number;
      allocated_tokens: number;
      compressed: boolean;
      dropped: boolean;
      reason: string;
    }[];
  };
  created_at: string;
}
