import { useState } from "react";
import { FileDiff } from "lucide-react";
import type { FileChange } from "../api/types";

interface ChangesPanelProps {
  changes: FileChange[];
}

export function ChangesPanel({ changes }: ChangesPanelProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = changes.find((c) => c.id === selectedId) ?? changes[0] ?? null;

  if (changes.length === 0) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-slate-500">
        No file changes recorded for this task yet.
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0">
      <div className="w-56 shrink-0 overflow-y-auto border-r border-slate-200 p-2 dark:border-slate-800">
        <div className="mb-2 px-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
          Changes ({changes.length})
        </div>
        <ul className="space-y-1">
          {changes.map((ch) => {
            const active = selected?.id === ch.id;
            const badgeCls =
              ch.kind === "create"
                ? "text-emerald-600 dark:text-emerald-400"
                : ch.kind === "delete"
                  ? "text-red-600 dark:text-red-400"
                  : "text-amber-600 dark:text-amber-400";
            return (
              <li key={ch.id}>
                <button
                  type="button"
                  onClick={() => setSelectedId(ch.id)}
                  className={`flex w-full items-center justify-between gap-1.5 rounded px-2 py-1.5 text-left text-xs ${
                    active
                      ? "bg-blue-100 font-medium text-blue-900 dark:bg-blue-950 dark:text-blue-100"
                      : "hover:bg-slate-100 dark:hover:bg-slate-800"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-1.5">
                    <FileDiff className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
                    <span className="truncate font-mono">{ch.path}</span>
                  </span>
                  <span className={`shrink-0 text-[10px] font-semibold uppercase ${badgeCls}`}>
                    {ch.kind[0]}·S{ch.step}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>

      <div className="min-w-0 flex-1 overflow-auto p-3">
        {selected && (
          <div>
            <div className="mb-2 flex items-center justify-between border-b border-slate-200 pb-1.5 text-xs dark:border-slate-800">
              <span className="font-mono font-semibold">{selected.path}</span>
              <span className="text-slate-500">
                Step {selected.step} · {selected.kind}
              </span>
            </div>
            <pre className="overflow-auto rounded bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100">
              {(selected.diff_text || "(no diff text)").split("\n").map((line, i) => {
                const cls = line.startsWith("+") && !line.startsWith("+++")
                  ? "text-emerald-400"
                  : line.startsWith("-") && !line.startsWith("---")
                    ? "text-red-400"
                    : line.startsWith("@@")
                      ? "text-cyan-400"
                      : "text-slate-300";
                return (
                  <div key={i} className={cls}>
                    {line}
                  </div>
                );
              })}
            </pre>
          </div>
        )}
      </div>
    </div>
  );
}
