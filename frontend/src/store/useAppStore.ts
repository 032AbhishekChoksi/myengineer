import { create } from "zustand";
import { apiClient, ApiError } from "../api/client";
import type {
  Message,
  ModelInfo,
  Project,
  ProjectCreate,
  StreamUsage,
  Task,
  TaskBudgets,
} from "../api/types";

interface AppState {
  projects: Project[];
  activeProjectId: string | null;
  messagesByProject: Record<string, Message[]>;
  tasksByProject: Record<string, Task[]>;
  activeTaskIdByProject: Record<string, string | null>;
  models: ModelInfo[];
  selectedModel: string;
  loadingProjects: boolean;
  loadingMessages: boolean;
  streaming: boolean;
  streamingText: string;
  streamingUsage: StreamUsage | null;
  streamError: string | null;
  lastFailedPrompt: string | null;
  abortController: AbortController | null;
  error: string | null;
  theme: "light" | "dark";

  toggleTheme: () => void;
  clearError: () => void;
  setSelectedModel: (modelId: string) => void;
  fetchModels: () => Promise<void>;
  fetchProjects: () => Promise<void>;
  selectProject: (projectId: string) => Promise<void>;
  createProject: (payload: ProjectCreate) => Promise<Project>;
  deleteProject: (projectId: string) => Promise<void>;
  fetchMessages: (projectId: string) => Promise<void>;
  fetchTasks: (projectId: string) => Promise<void>;
  selectTask: (projectId: string, taskId: string) => void;
  startTask: (projectId: string, goal: string, budgets?: TaskBudgets) => Promise<Task>;
  cancelTask: (taskId: string) => Promise<void>;
  decideApproval: (
    taskId: string,
    approvalId: string,
    decision: "approve" | "deny",
    reason?: string,
  ) => Promise<void>;
  rollbackTask: (taskId: string, toStep: number) => Promise<void>;
  startChatStream: (projectId: string, content: string) => Promise<void>;
  stopChatStream: () => void;
}

function getInitialTheme(): "light" | "dark" {
  if (typeof window === "undefined") return "dark";
  const saved = window.localStorage.getItem("myengineer_theme");
  if (saved === "light" || saved === "dark") return saved;
  return "dark";
}

function applyThemeClass(theme: "light" | "dark"): void {
  if (typeof document === "undefined") return;
  document.documentElement.classList.toggle("dark", theme === "dark");
  window.localStorage.setItem("myengineer_theme", theme);
}

const initialTheme = getInitialTheme();
applyThemeClass(initialTheme);

function formatError(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "An unexpected error occurred";
}

export const useAppStore = create<AppState>((set, get) => ({
  projects: [],
  activeProjectId: null,
  messagesByProject: {},
  tasksByProject: {},
  activeTaskIdByProject: {},
  models: [],
  selectedModel: "fake/fake-coding",
  loadingProjects: false,
  loadingMessages: false,
  streaming: false,
  streamingText: "",
  streamingUsage: null,
  streamError: null,
  lastFailedPrompt: null,
  abortController: null,
  error: null,
  theme: initialTheme,

  toggleTheme: () => {
    const next = get().theme === "dark" ? "light" : "dark";
    applyThemeClass(next);
    set({ theme: next });
  },

  clearError: () => set({ error: null, streamError: null }),

  setSelectedModel: (modelId: string) => set({ selectedModel: modelId }),

  fetchModels: async () => {
    try {
      const models = await apiClient.listModels();
      set((state) => {
        const currentExists = models.some((m) => m.id === state.selectedModel);
        const firstAvailable = models.find((m) => m.available)?.id ?? models[0]?.id;
        return {
          models,
          selectedModel: currentExists ? state.selectedModel : (firstAvailable ?? "fake/fake-coding"),
        };
      });
    } catch (err) {
      set({ error: formatError(err) });
    }
  },

  fetchProjects: async () => {
    set({ loadingProjects: true, error: null });
    try {
      const projects = await apiClient.listProjects();
      const currentActive = get().activeProjectId;
      const nextActive =
        currentActive && projects.some((p) => p.id === currentActive)
          ? currentActive
          : (projects[0]?.id ?? null);
      set({ projects, activeProjectId: nextActive, loadingProjects: false });
      if (nextActive) {
        await Promise.all([get().fetchMessages(nextActive), get().fetchTasks(nextActive)]);
      }
    } catch (err) {
      set({ error: formatError(err), loadingProjects: false });
    }
  },

  selectProject: async (projectId: string) => {
    set({ activeProjectId: projectId, error: null, streamError: null });
    await Promise.all([get().fetchMessages(projectId), get().fetchTasks(projectId)]);
  },

  createProject: async (payload: ProjectCreate) => {
    set({ error: null });
    try {
      const created = await apiClient.createProject(payload);
      set((state) => ({
        projects: [created, ...state.projects],
        activeProjectId: created.id,
        messagesByProject: { ...state.messagesByProject, [created.id]: [] },
      }));
      return created;
    } catch (err) {
      set({ error: formatError(err) });
      throw err;
    }
  },

  deleteProject: async (projectId: string) => {
    set({ error: null });
    try {
      await apiClient.deleteProject(projectId);
      set((state) => {
        const remaining = state.projects.filter((p) => p.id !== projectId);
        const nextActive =
          state.activeProjectId === projectId ? (remaining[0]?.id ?? null) : state.activeProjectId;
        const restMessages = { ...state.messagesByProject };
        delete restMessages[projectId];
        return {
          projects: remaining,
          activeProjectId: nextActive,
          messagesByProject: restMessages,
        };
      });
    } catch (err) {
      set({ error: formatError(err) });
    }
  },

  fetchMessages: async (projectId: string) => {
    set({ loadingMessages: true, error: null });
    try {
      const page = await apiClient.listMessages(projectId);
      set((state) => ({
        messagesByProject: { ...state.messagesByProject, [projectId]: page.items },
        loadingMessages: false,
      }));
    } catch (err) {
      set({ error: formatError(err), loadingMessages: false });
    }
  },

  fetchTasks: async (projectId: string) => {
    try {
      const page = await apiClient.listTasks(projectId);
      set((state) => {
        const current = state.activeTaskIdByProject[projectId];
        const exists = current && page.items.some((t) => t.id === current);
        const nextTaskId = exists ? current : (page.items[0]?.id ?? null);
        return {
          tasksByProject: { ...state.tasksByProject, [projectId]: page.items },
          activeTaskIdByProject: { ...state.activeTaskIdByProject, [projectId]: nextTaskId },
        };
      });
    } catch (err) {
      set({ error: formatError(err) });
    }
  },

  selectTask: (projectId: string, taskId: string) => {
    set((state) => ({
      activeTaskIdByProject: { ...state.activeTaskIdByProject, [projectId]: taskId },
    }));
  },

  startTask: async (projectId: string, goal: string, budgets?: TaskBudgets) => {
    set({ error: null });
    try {
      const task = await apiClient.createTask(projectId, {
        goal,
        model: get().selectedModel,
        budgets: budgets ?? null,
      });
      set((state) => ({
        tasksByProject: {
          ...state.tasksByProject,
          [projectId]: [task, ...(state.tasksByProject[projectId] ?? [])],
        },
        activeTaskIdByProject: {
          ...state.activeTaskIdByProject,
          [projectId]: task.id,
        },
      }));
      return task;
    } catch (err) {
      set({ error: formatError(err) });
      throw err;
    }
  },

  cancelTask: async (taskId: string) => {
    try {
      await apiClient.cancelTask(taskId);
    } catch (err) {
      set({ error: formatError(err) });
    }
  },

  decideApproval: async (
    taskId: string,
    approvalId: string,
    decision: "approve" | "deny",
    reason?: string,
  ) => {
    try {
      await apiClient.decideApproval(taskId, approvalId, decision, reason);
    } catch (err) {
      set({ error: formatError(err) });
    }
  },

  rollbackTask: async (taskId: string, toStep: number) => {
    try {
      await apiClient.rollbackTask(taskId, toStep);
    } catch (err) {
      set({ error: formatError(err) });
    }
  },

  startChatStream: async (projectId: string, content: string) => {
    const controller = new AbortController();
    const optimisticUserMsg: Message = {
      id: `temp-${Date.now()}`,
      project_id: projectId,
      role: "user",
      content,
      model: null,
      is_partial: false,
      input_tokens: null,
      output_tokens: null,
      cost_usd: null,
      created_at: new Date().toISOString(),
    };

    set((state) => ({
      streaming: true,
      streamingText: "",
      streamingUsage: null,
      streamError: null,
      lastFailedPrompt: null,
      abortController: controller,
      messagesByProject: {
        ...state.messagesByProject,
        [projectId]: [...(state.messagesByProject[projectId] ?? []), optimisticUserMsg],
      },
    }));

    try {
      await apiClient.streamChat(
        projectId,
        { content, model: get().selectedModel },
        {
          onDelta: (delta) =>
            set((state) => ({ streamingText: state.streamingText + delta })),
          onUsage: (usage) => set({ streamingUsage: usage }),
          onError: (err) => set({ streamError: err.message, lastFailedPrompt: content }),
          onDone: () => {},
        },
        controller.signal,
      );
      await get().fetchMessages(projectId);
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        set({ streamError: formatError(err), lastFailedPrompt: content });
      }
      await get().fetchMessages(projectId);
    } finally {
      set({
        streaming: false,
        streamingText: "",
        streamingUsage: null,
        abortController: null,
      });
    }
  },

  stopChatStream: () => {
    const controller = get().abortController;
    if (controller) {
      controller.abort();
    }
  },
}));
