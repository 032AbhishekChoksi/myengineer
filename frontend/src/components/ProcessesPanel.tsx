import { Square, TerminalSquare } from "lucide-react";
import { apiClient } from "../api/client";
import type { LiveProcessItem } from "../realtime/types";

interface ProcessesPanelProps {
  taskId: string | null;
  processes: LiveProcessItem[];
}

export function ProcessesPanel({ taskId, processes }: ProcessesPanelProps) {
  const handleStop = async (name: string) => {
    if (!taskId) return;
    await apiClient.stopTaskProcess(taskId, name);
  };

  return (
    <div className="flex h-full flex-col gap-3 overflow-auto p-3 text-xs">
      <div className="flex items-center gap-1.5 border-b border-slate-200 pb-2 font-semibold text-slate-800 dark:border-slate-800 dark:text-slate-100">
        <TerminalSquare className="h-4 w-4" aria-hidden="true" />
        Background Processes ({processes.length})
      </div>

      {processes.length === 0 ? (
        <p className="text-slate-500">No background processes started in this task.</p>
      ) : (
        processes.map((proc) => (
          <div
            key={proc.name}
            className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900"
          >
            <div className="flex items-center justify-between gap-2">
              <div>
                <span className="font-semibold">{proc.name}</span>{" "}
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] uppercase dark:bg-slate-800">
                  {proc.status}
                </span>
                {proc.port && (
                  <span className="ml-2 text-[11px] text-indigo-600 dark:text-indigo-400">
                    port :{proc.port}
                  </span>
                )}
              </div>
              {proc.status === "running" && taskId && (
                <button
                  type="button"
                  onClick={() => void handleStop(proc.name)}
                  className="inline-flex items-center gap-1 rounded bg-rose-600 px-2 py-1 text-[11px] text-white hover:bg-rose-700"
                >
                  <Square className="h-3 w-3" aria-hidden="true" />
                  Stop
                </button>
              )}
            </div>
            <div className="mt-1 font-mono text-[11px] text-slate-500">{proc.command}</div>
            {proc.logs.length > 0 && (
              <pre className="mt-2 max-h-40 overflow-auto rounded bg-slate-950 p-2 font-mono text-[11px] text-slate-100">
                {proc.logs.join("")}
              </pre>
            )}
          </div>
        ))
      )}
    </div>
  );
}
