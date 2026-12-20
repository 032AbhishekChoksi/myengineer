import type {
  ApiErrorEnvelope,
  Approval,
  EventEnvelope,
  FileChange,
  FileContent,
  FileTreeNode,
  HealthStatus,
  Message,
  MessageCreate,
  MessagePage,
  ModelInfo,
  ModelRolesPayload,
  PlanStep,
  PlanVersion,
  Project,
  ProjectCreate,
  ProviderStatus,
  ProviderTestResult,
  RollbackResponse,
  StreamUsage,
  Task,
  TaskCreate,
  TaskPage,
  TaskPlanPayload,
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
  createTask(projectId: string, payload: TaskCreate): Promise<Task> {
    return request<Task>(`/api/projects/${projectId}/tasks`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  listTasks(projectId: string, limit = 30, offset = 0): Promise<TaskPage> {
    return request<TaskPage>(
      `/api/projects/${projectId}/tasks?limit=${limit}&offset=${offset}`,
    );
  },
  getTask(taskId: string): Promise<Task> {
    return request<Task>(`/api/tasks/${taskId}`);
  },
  cancelTask(taskId: string): Promise<Task> {
    return request<Task>(`/api/tasks/${taskId}/cancel`, { method: "POST" });
  },
  decideApproval(
    taskId: string,
    approvalId: string,
    decision: "approve" | "deny",
    reason?: string,
  ): Promise<Approval> {
    return request<Approval>(`/api/tasks/${taskId}/approvals/${approvalId}`, {
      method: "POST",
      body: JSON.stringify({ decision, reason: reason ?? null }),
    });
  },
  getTaskEvents(taskId: string, afterSeq = 0, limit = 1000): Promise<EventEnvelope[]> {
    return request<EventEnvelope[]>(
      `/api/tasks/${taskId}/events?after_seq=${afterSeq}&limit=${limit}`,
    );
  },
  getTaskChanges(taskId: string): Promise<FileChange[]> {
    return request<FileChange[]>(`/api/tasks/${taskId}/changes`);
  },
  rollbackTask(taskId: string, toStep: number): Promise<RollbackResponse> {
    return request<RollbackResponse>(`/api/tasks/${taskId}/rollback`, {
      method: "POST",
      body: JSON.stringify({ to_step: toStep }),
    });
  },
  getProjectFiles(projectId: string): Promise<FileTreeNode[]> {
    return request<FileTreeNode[]>(`/api/projects/${projectId}/files`);
  },
  getFileContent(projectId: string, path: string): Promise<FileContent> {
    return request<FileContent>(
      `/api/projects/${projectId}/files/content?path=${encodeURIComponent(path)}`,
    );
  },
  putFileContent(
    projectId: string,
    path: string,
    content: string,
    ifMatchEtag: string,
  ): Promise<FileContent> {
    return request<FileContent>(`/api/projects/${projectId}/files/content`, {
      method: "PUT",
      body: JSON.stringify({ path, content, if_match_etag: ifMatchEtag }),
    });
  },
  getTaskPlan(taskId: string): Promise<TaskPlanPayload> {
    return request<TaskPlanPayload>(`/api/tasks/${taskId}/plan`);
  },
  editTaskPlan(taskId: string, steps: PlanStep[]): Promise<PlanVersion> {
    return request<PlanVersion>(`/api/tasks/${taskId}/plan`, {
      method: "PUT",
      body: JSON.stringify({ steps }),
    });
  },
  approveTaskPlan(taskId: string, approved = true): Promise<{ task_id: string; approved: boolean }> {
    return request<{ task_id: string; approved: boolean }>(`/api/tasks/${taskId}/plan/approve`, {
      method: "POST",
      body: JSON.stringify({ approved }),
    });
  },
  answerClarification(taskId: string, clarificationId: string, answer: string): Promise<unknown> {
    return request(`/api/tasks/${taskId}/clarifications/${clarificationId}`, {
      method: "POST",
      body: JSON.stringify({ answer }),
    });
  },
  queueUserNote(taskId: string, content: string): Promise<{ id: string; status: string }> {
    return request(`/api/tasks/${taskId}/notes`, {
      method: "POST",
      body: JSON.stringify({ content }),
    });
  },
  updateProjectSettings(
    projectId: string,
    settings: Record<string, unknown>,
  ): Promise<Project> {
    return request<Project>(`/api/projects/${projectId}/settings`, {
      method: "PATCH",
      body: JSON.stringify(settings),
    });
  },
  getProjectProfile(projectId: string): Promise<import("./types").ProjectProfile> {
    return request(`/api/projects/${projectId}/profile`);
  },
  runManualVerify(
    projectId: string,
    kind = "test",
    targets: string[] = [],
  ): Promise<Record<string, unknown>> {
    return request(`/api/projects/${projectId}/verify`, {
      method: "POST",
      body: JSON.stringify({ kind, targets }),
    });
  },
  listTaskVerifications(taskId: string): Promise<import("./types").VerificationRunItem[]> {
    return request(`/api/tasks/${taskId}/verifications`);
  },
  listFixAttempts(taskId: string): Promise<import("./types").FixAttemptItem[]> {
    return request(`/api/tasks/${taskId}/attempts`);
  },
  listIntegrityFlags(taskId: string): Promise<import("./types").IntegrityFlagItem[]> {
    return request(`/api/tasks/${taskId}/integrity-flags`);
  },
  decideIntegrityFlag(
    taskId: string,
    flagId: string,
    decision: "approve" | "reject",
    reason?: string,
  ): Promise<{ id: string; status: string }> {
    return request(`/api/tasks/${taskId}/integrity-flags/${flagId}`, {
      method: "POST",
      body: JSON.stringify({ decision, reason }),
    });
  },
  getFailureReport(taskId: string): Promise<{ report: Record<string, unknown> | null }> {
    return request(`/api/tasks/${taskId}/failure-report`);
  },
  listTaskProcesses(taskId: string): Promise<import("./types").ProcessRecordItem[]> {
    return request(`/api/tasks/${taskId}/processes`);
  },
  stopTaskProcess(taskId: string, name: string): Promise<{ name: string; status: string }> {
    return request(`/api/tasks/${taskId}/processes/${encodeURIComponent(name)}/stop`, {
      method: "POST",
    });
  },
  getIndexStatus(projectId: string): Promise<import("./types").IndexStatusItem> {
    return request(`/api/projects/${projectId}/index/status`);
  },
  rebuildIndex(
    projectId: string,
    scope: "all" | "embeddings" = "all",
  ): Promise<import("./types").IndexStatusItem> {
    return request(`/api/projects/${projectId}/index/rebuild`, {
      method: "POST",
      body: JSON.stringify({ scope }),
    });
  },
  searchProjectCode(
    projectId: string,
    q: string,
    mode: "auto" | "lexical" | "semantic" | "symbol" = "auto",
  ): Promise<import("./types").CodeSearchHit[]> {
    return request(
      `/api/projects/${projectId}/search?q=${encodeURIComponent(q)}&mode=${mode}`,
    );
  },
  getProjectRepomap(
    projectId: string,
    focus?: string,
    budget = 1500,
  ): Promise<{ repomap: string; budget_tokens: number }> {
    const f = focus ? `&focus=${encodeURIComponent(focus)}` : "";
    return request(`/api/projects/${projectId}/repomap?budget=${budget}${f}`);
  },
  listPins(projectId: string): Promise<import("./types").PinItem[]> {
    return request(`/api/projects/${projectId}/pins`);
  },
  createPin(
    projectId: string,
    path: string,
    startLine?: number,
    endLine?: number,
  ): Promise<import("./types").PinItem> {
    return request(`/api/projects/${projectId}/pins`, {
      method: "POST",
      body: JSON.stringify({ path, start_line: startLine ?? null, end_line: endLine ?? null }),
    });
  },
  deletePin(projectId: string, pinId: string): Promise<{ status: string }> {
    return request(`/api/projects/${projectId}/pins?pin_id=${encodeURIComponent(pinId)}`, {
      method: "DELETE",
    });
  },
  listMemory(projectId: string): Promise<import("./types").MemoryEntryItem[]> {
    return request(`/api/projects/${projectId}/memory`);
  },
  addMemory(
    projectId: string,
    kind: string,
    text: string,
  ): Promise<import("./types").MemoryEntryItem> {
    return request(`/api/projects/${projectId}/memory`, {
      method: "PATCH",
      body: JSON.stringify({ kind, text }),
    });
  },
  acceptMemory(projectId: string, entryId: string): Promise<{ id: string; status: string }> {
    return request(`/api/projects/${projectId}/memory/${entryId}/accept`, { method: "POST" });
  },
  rejectMemory(projectId: string, entryId: string): Promise<{ id: string; status: string }> {
    return request(`/api/projects/${projectId}/memory/${entryId}/reject`, { method: "POST" });
  },
  getTaskContextSnapshots(taskId: string): Promise<import("./types").ContextSnapshotItem[]> {
    return request(`/api/tasks/${taskId}/context`);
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
