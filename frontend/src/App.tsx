import { Suspense, lazy, useEffect, useState } from "react";
import { BrowserRouter, Route, Routes, useNavigate } from "react-router-dom";
import { CommandPalette } from "./components/CommandPalette";
import { Sidebar } from "./components/Sidebar";
import { WorkspaceView } from "./components/WorkspaceView";
import { useAppStore } from "./store/useAppStore";

const SettingsPage = lazy(() =>
  import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage }))
);
const UsagePage = lazy(() =>
  import("./pages/UsagePage").then((m) => ({ default: m.UsagePage }))
);
const LoginPage = lazy(() =>
  import("./pages/LoginPage").then((m) => ({ default: m.LoginPage }))
);
const SecurityPage = lazy(() =>
  import("./pages/SecurityPage").then((m) => ({ default: m.SecurityPage }))
);
const AdminPage = lazy(() =>
  import("./pages/AdminPage").then((m) => ({ default: m.AdminPage }))
);
const EvalsPage = lazy(() =>
  import("./pages/EvalsPage").then((m) => ({ default: m.EvalsPage }))
);

function WorkspaceShell() {
  const { error, clearError, fetchProjects, fetchModels } = useAppStore();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    void fetchProjects();
    void fetchModels();
  }, [fetchProjects, fetchModels]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-white text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <Sidebar />
      <div className="flex flex-1 flex-col overflow-hidden">
        {error && (
          <div
            role="alert"
            className="flex items-center justify-between border-b border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800 dark:border-red-900/60 dark:bg-red-950/60 dark:text-red-200"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={clearError}
              className="rounded px-2 py-0.5 text-xs font-medium hover:bg-red-100 dark:hover:bg-red-900/60"
            >
              Dismiss
            </button>
          </div>
        )}
        <Suspense fallback={<div className="p-6 text-xs text-slate-500">Loading...</div>}>
          <Routes>
            <Route path="/" element={<WorkspaceView />} />
            <Route path="/login" element={<LoginPage onSuccess={() => navigate("/")} />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/security" element={<SecurityPage />} />
            <Route path="/admin" element={<AdminPage />} />
            <Route path="/evals" element={<EvalsPage />} />
            <Route path="/usage" element={<UsagePage />} />
            <Route path="*" element={<WorkspaceView />} />
          </Routes>
        </Suspense>
      </div>
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        items={[
          { id: "workspace", label: "Go to Workspace", shortcut: "G W", onSelect: () => navigate("/") },
          { id: "settings", label: "Open Settings", shortcut: "G S", onSelect: () => navigate("/settings") },
          { id: "security", label: "Security, Sessions & Tokens", onSelect: () => navigate("/security") },
          { id: "admin", label: "Admin Console", onSelect: () => navigate("/admin") },
          { id: "usage", label: "Usage & Costs", onSelect: () => navigate("/usage") },
        ]}
      />
    </div>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <WorkspaceShell />
    </BrowserRouter>
  );
}

export default App;
