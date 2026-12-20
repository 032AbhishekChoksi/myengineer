import { Globe, Square } from "lucide-react";
import type { BrowserState } from "../realtime/types";

interface BrowserPanelProps {
  taskId: string | null;
  browser: BrowserState;
}

export function BrowserPanel({ taskId, browser }: BrowserPanelProps) {
  const handleStop = async () => {
    if (!taskId) return;
    await fetch(`/api/tasks/${taskId}/browser/close`, { method: "POST" });
  };

  return (
    <div className="flex h-full flex-col text-xs">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-1.5 dark:border-slate-800">
        <div className="flex items-center gap-2 truncate">
          <Globe className="h-3.5 w-3.5 text-indigo-500" aria-hidden="true" />
          <span className="font-medium">
            {browser.active ? "Agent is browsing" : "Browser idle"}
          </span>
          {browser.url && <span className="truncate font-mono text-slate-500">{browser.url}</span>}
        </div>
        {browser.active && taskId && (
          <button
            type="button"
            onClick={() => void handleStop()}
            className="inline-flex items-center gap-1 rounded bg-red-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-red-700"
          >
            <Square className="h-3 w-3" aria-hidden="true" />
            Stop browser
          </button>
        )}
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-3">
        {browser.latestFrameB64 ? (
          <img
            src={`data:image/jpeg;base64,${browser.latestFrameB64}`}
            alt={`Browser view of ${browser.url}`}
            className="max-h-80 w-full rounded border border-slate-200 object-contain dark:border-slate-800"
          />
        ) : (
          <div className="flex h-48 items-center justify-center rounded border border-dashed border-slate-300 text-slate-500 dark:border-slate-700">
            No live browser frame yet.
          </div>
        )}

        {browser.actions.length > 0 && (
          <div className="space-y-1">
            <div className="text-[11px] font-semibold uppercase text-slate-500">Action Log</div>
            {browser.actions.map((act, i) => (
              <div key={i} className="rounded bg-slate-100 px-2 py-1 font-mono text-[11px] dark:bg-slate-900">
                <span className="font-semibold">{act.action}</span> {act.detail}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
