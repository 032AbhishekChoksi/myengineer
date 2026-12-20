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
