import type {
  ApiErrorEnvelope,
  HealthStatus,
  Message,
  MessageCreate,
  MessagePage,
  ModelInfo,
  ModelRolesPayload,
  Project,
  ProjectCreate,
  ProviderStatus,
  ProviderTestResult,
  StreamUsage,
  UsageSummary,
} from "./types";

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly requestId: string;

  constructor(code: string, message: string, status: number, requestId = "") {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.requestId = requestId;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let code = `http_${response.status}`;
    let message = response.statusText || "Request failed";
    let requestId = response.headers.get("X-Request-ID") ?? "";

    try {
      const body = (await response.json()) as Partial<ApiErrorEnvelope>;
      if (body.error) {
        code = body.error.code || code;
        message = body.error.message || message;
        requestId = body.error.request_id || requestId;
      }
    } catch {
      // Non-JSON error body
    }
    throw new ApiError(code, message, response.status, requestId);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export interface ChatStreamCallbacks {
  onDelta: (delta: string) => void;
  onUsage: (usage: StreamUsage) => void;
  onError: (err: { code: string; message: string }) => void;
  onDone: (info: { message_id: string; is_partial: boolean }) => void;
}

export const apiClient = {
  health(): Promise<HealthStatus> {
    return request<HealthStatus>("/api/health");
  },
  listProjects(): Promise<Project[]> {
    return request<Project[]>("/api/projects");
  },
  createProject(payload: ProjectCreate): Promise<Project> {
    return request<Project>("/api/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  deleteProject(projectId: string): Promise<void> {
    return request<void>(`/api/projects/${projectId}`, {
      method: "DELETE",
    });
  },
  listMessages(projectId: string, cursor?: string | null, limit = 50): Promise<MessagePage> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (cursor) {
      params.set("cursor", cursor);
    }
    return request<MessagePage>(`/api/projects/${projectId}/messages?${params.toString()}`);
  },
  createMessage(projectId: string, payload: MessageCreate): Promise<Message> {
    return request<Message>(`/api/projects/${projectId}/messages`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  listModels(): Promise<ModelInfo[]> {
    return request<ModelInfo[]>("/api/llm/models");
  },
  listProviders(): Promise<ProviderStatus[]> {
    return request<ProviderStatus[]>("/api/settings/providers");
  },
  updateProvider(
    provider: string,
    payload: { api_key?: string | null; base_url?: string | null },
  ): Promise<ProviderStatus> {
    return request<ProviderStatus>(`/api/settings/providers/${provider}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },
  deleteProvider(provider: string): Promise<void> {
    return request<void>(`/api/settings/providers/${provider}`, {
      method: "DELETE",
    });
  },
  testProvider(provider: string): Promise<ProviderTestResult> {
    return request<ProviderTestResult>(`/api/settings/providers/${provider}/test`, {
      method: "POST",
    });
  },
  getModelRoles(): Promise<ModelRolesPayload> {
    return request<ModelRolesPayload>("/api/settings/model-roles");
  },
  updateModelRoles(payload: ModelRolesPayload): Promise<ModelRolesPayload> {
    return request<ModelRolesPayload>("/api/settings/model-roles", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },
  getUsage(projectId?: string): Promise<UsageSummary> {
    const params = new URLSearchParams();
    if (projectId) params.set("project_id", projectId);
    const qs = params.toString();
    return request<UsageSummary>(`/api/llm/usage${qs ? `?${qs}` : ""}`);
  },
  async streamChat(
    projectId: string,
    payload: { content: string; model?: string | null; role?: string | null },
    callbacks: ChatStreamCallbacks,
    signal: AbortSignal,
  ): Promise<void> {
    const response = await fetch(`/api/projects/${projectId}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    });

    if (!response.ok || !response.body) {
      throw new ApiError("stream_error", `Chat request failed (${response.status})`, response.status);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";

      for (const frame of frames) {
        let eventName = "message";
        let dataLine = "";
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLine += line.slice(5).trim();
          }
        }
        if (!dataLine) continue;
        const parsed = JSON.parse(dataLine) as Record<string, unknown>;
        if (eventName === "delta" && typeof parsed.delta === "string") {
          callbacks.onDelta(parsed.delta);
        } else if (eventName === "usage") {
          callbacks.onUsage(parsed as unknown as StreamUsage);
        } else if (eventName === "error") {
          callbacks.onError({
            code: String(parsed.code ?? "llm_error"),
            message: String(parsed.message ?? "LLM request failed"),
          });
        } else if (eventName === "done") {
          callbacks.onDone({
            message_id: String(parsed.message_id ?? ""),
            is_partial: Boolean(parsed.is_partial),
          });
        }
      }
    }
  },
};
