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
  created_at: string;
  pending_approvals?: Approval[];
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
