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
