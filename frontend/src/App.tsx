import { useEffect } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Sidebar } from "./components/Sidebar";
import { WorkspaceView } from "./components/WorkspaceView";
import { SettingsPage } from "./pages/SettingsPage";
import { UsagePage } from "./pages/UsagePage";
import { useAppStore } from "./store/useAppStore";

function WorkspaceShell() {
  const { error, clearError, fetchProjects, fetchModels } = useAppStore();

  useEffect(() => {
    void fetchProjects();
    void fetchModels();
  }, [fetchProjects, fetchModels]);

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
        <Routes>
          <Route path="/" element={<WorkspaceView />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/usage" element={<UsagePage />} />
          <Route path="*" element={<WorkspaceView />} />
        </Routes>
      </div>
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
