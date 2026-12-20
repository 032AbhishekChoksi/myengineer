import { useEffect, useState } from "react";
import { Layers, X } from "lucide-react";
import { apiClient } from "../api/client";
import type { ContextSnapshotItem } from "../api/types";

interface ContextInspectorProps {
  taskId: string | null;
  contextStats: {
    totalTokens: number;
    availableBudget: number;
    droppedBlocks: string[];
    maskedToolResults: number;
  } | null;
}

export function ContextMeterAndInspector({ taskId, contextStats }: ContextInspectorProps) {
  const [open, setOpen] = useState(false);
  const [snapshots, setSnapshots] = useState<ContextSnapshotItem[]>([]);

  useEffect(() => {
    if (!open || !taskId) return;
    apiClient.getTaskContextSnapshots(taskId).then(setSnapshots).catch(() => undefined);
  }, [open, taskId]);

  const total = contextStats?.totalTokens ?? 0;
  const avail = contextStats?.availableBudget ?? 128000;
  const pct = Math.min(100, Math.round((total / Math.max(1, avail)) * 100));

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1.5 rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
        title="Open Context Inspector"
      >
        <Layers className="h-3 w-3 text-indigo-600 dark:text-indigo-400" aria-hidden="true" />
        <span>
          Context: {total.toLocaleString()} / {avail.toLocaleString()} ({pct}%)
        </span>
      </button>

      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Context Inspector"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
        >
          <div className="flex max-h-[80vh] w-full max-w-2xl flex-col rounded-lg border border-slate-200 bg-white shadow-xl dark:border-slate-700 dark:bg-slate-900">
            <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2.5 dark:border-slate-800">
              <h2 className="text-sm font-semibold">Context Inspector</h2>
              <button
                type="button"
                aria-label="Close Context Inspector"
                onClick={() => setOpen(false)}
                className="rounded p-1 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-3 overflow-auto p-4 text-xs">
              {contextStats && (
                <div className="rounded border border-slate-200 bg-slate-50 p-2.5 dark:border-slate-800 dark:bg-slate-950">
                  <div>
                    Tokens: <strong>{contextStats.totalTokens}</strong> /{" "}
                    {contextStats.availableBudget}
                  </div>
                  <div>Masked tool results: {contextStats.maskedToolResults}</div>
                  {contextStats.droppedBlocks.length > 0 && (
                    <div className="text-amber-700 dark:text-amber-300">
                      Dropped blocks: {contextStats.droppedBlocks.join(", ")}
                    </div>
                  )}
                </div>
              )}
              {snapshots.length === 0 ? (
                <p className="text-slate-500">No persisted context snapshots for this task.</p>
              ) : (
                snapshots.map((snap) => (
                  <div
                    key={snap.id}
                    className="rounded border border-slate-200 p-2.5 dark:border-slate-800"
                  >
                    <div className="font-semibold">
                      Step {snap.step} — {snap.report.total_tokens} /{" "}
                      {snap.report.available_budget} tokens
                    </div>
                    <div className="mt-1.5 space-y-1">
                      {snap.report.blocks.map((b) => (
                        <div key={b.name} className="flex items-center justify-between text-[11px]">
                          <span className="font-mono">{b.name}</span>
                          <span>
                            {b.allocated_tokens} / {b.original_tokens} tok ({b.reason})
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
