import { create } from "zustand";
import { apiClient, ApiError } from "../api/client";
import type { Message, Project, ProjectCreate } from "../api/types";

interface AppState {
  projects: Project[];
  activeProjectId: string | null;
  messagesByProject: Record<string, Message[]>;
  loadingProjects: boolean;
  loadingMessages: boolean;
  error: string | null;
  theme: "light" | "dark";

  toggleTheme: () => void;
  clearError: () => void;
  fetchProjects: () => Promise<void>;
  selectProject: (projectId: string) => Promise<void>;
  createProject: (payload: ProjectCreate) => Promise<Project>;
  deleteProject: (projectId: string) => Promise<void>;
  fetchMessages: (projectId: string) => Promise<void>;
  sendMessage: (projectId: string, content: string) => Promise<void>;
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
  loadingProjects: false,
  loadingMessages: false,
  error: null,
  theme: initialTheme,

  toggleTheme: () => {
    const next = get().theme === "dark" ? "light" : "dark";
    applyThemeClass(next);
    set({ theme: next });
  },

  clearError: () => set({ error: null }),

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
        await get().fetchMessages(nextActive);
      }
    } catch (err) {
      set({ error: formatError(err), loadingProjects: false });
    }
  },

  selectProject: async (projectId: string) => {
    set({ activeProjectId: projectId, error: null });
    await get().fetchMessages(projectId);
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

  sendMessage: async (projectId: string, content: string) => {
    set({ error: null });
    try {
      const created = await apiClient.createMessage(projectId, {
        role: "user",
        content,
      });
      set((state) => ({
        messagesByProject: {
          ...state.messagesByProject,
          [projectId]: [...(state.messagesByProject[projectId] ?? []), created],
        },
      }));
    } catch (err) {
      set({ error: formatError(err) });
    }
  },
}));
