import { useEffect, useState } from "react";
import { Map as MapIcon, RefreshCw } from "lucide-react";
import { apiClient } from "../api/client";

interface RepoMapPanelProps {
  projectId: string | null;
}

export function RepoMapPanel({ projectId }: RepoMapPanelProps) {
  const [focus, setFocus] = useState("");
  const [repomap, setRepomap] = useState("");
  const [loading, setLoading] = useState(false);

  const loadMap = async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const res = await apiClient.getProjectRepomap(projectId, focus.trim() || undefined, 1500);
      setRepomap(res.repomap);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadMap();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  return (
    <div className="flex h-full flex-col gap-3 overflow-auto p-3 text-xs">
      <div className="flex items-center justify-between gap-2 border-b border-slate-200 pb-2 dark:border-slate-800">
        <div className="flex items-center gap-1.5 font-semibold text-slate-800 dark:text-slate-100">
          <MapIcon className="h-4 w-4" aria-hidden="true" />
          Repository Map
        </div>
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={focus}
            onChange={(e) => setFocus(e.target.value)}
            placeholder="Focus paths (comma-separated)..."
            aria-label="Repo map focus paths"
            className="rounded border border-slate-300 bg-transparent px-2 py-1 text-[11px] dark:border-slate-700"
          />
          <button
            type="button"
            disabled={!projectId || loading}
            onClick={() => void loadMap()}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            Refresh
          </button>
        </div>
      </div>

      <pre className="flex-1 overflow-auto rounded border border-slate-200 bg-slate-50 p-2.5 font-mono text-[11px] leading-relaxed dark:border-slate-800 dark:bg-slate-950">
        {repomap || "No repository map available yet. Rebuild index first."}
      </pre>
    </div>
  );
}
