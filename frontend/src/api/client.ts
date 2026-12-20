import type {
  ApiErrorEnvelope,
  HealthStatus,
  Message,
  MessageCreate,
  MessagePage,
  Project,
  ProjectCreate,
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
};
