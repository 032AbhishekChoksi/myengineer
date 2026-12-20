import { useEffect, useState } from "react";
import { Brain, Check, PinOff, Plus, X } from "lucide-react";
import { apiClient } from "../api/client";
import type { MemoryEntryItem, PinItem } from "../api/types";

interface MemoryPanelProps {
  projectId: string | null;
}

export function MemoryPanel({ projectId }: MemoryPanelProps) {
  const [entries, setEntries] = useState<MemoryEntryItem[]>([]);
  const [pins, setPins] = useState<PinItem[]>([]);
  const [kind, setKind] = useState("decision");
  const [text, setText] = useState("");

  const refresh = () => {
    if (!projectId) return;
    apiClient.listMemory(projectId).then(setEntries).catch(() => undefined);
    apiClient.listPins(projectId).then(setPins).catch(() => undefined);
  };

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!projectId || !text.trim()) return;
    await apiClient.addMemory(projectId, kind, text.trim());
    setText("");
    refresh();
  };

  const handleAccept = async (id: string) => {
    if (!projectId) return;
    await apiClient.acceptMemory(projectId, id);
    refresh();
  };

  const handleReject = async (id: string) => {
    if (!projectId) return;
    await apiClient.rejectMemory(projectId, id);
    refresh();
  };

  const handleUnpin = async (pinId: string) => {
    if (!projectId) return;
    await apiClient.deletePin(projectId, pinId);
    refresh();
  };

  return (
    <div className="flex h-full flex-col gap-3 overflow-auto p-3 text-xs">
      <div className="flex items-center gap-1.5 border-b border-slate-200 pb-2 font-semibold text-slate-800 dark:border-slate-800 dark:text-slate-100">
        <Brain className="h-4 w-4" aria-hidden="true" />
        Project Memory &amp; Pinned Context
      </div>

      <form onSubmit={(e) => void handleAdd(e)} className="flex items-center gap-2">
        <select
          aria-label="Memory kind"
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          className="rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="decision">Decision</option>
          <option value="convention">Convention</option>
          <option value="known_issue">Known Issue</option>
          <option value="user_preference">Preference</option>
        </select>
        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Add project memory note..."
          aria-label="Memory text"
          className="flex-1 rounded border border-slate-300 bg-transparent px-2.5 py-1 text-xs dark:border-slate-700"
        />
        <button
          type="submit"
          disabled={!projectId || !text.trim()}
          className="inline-flex items-center gap-1 rounded bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          Add
        </button>
      </form>

      <div className="space-y-2">
        {entries.length === 0 ? (
          <p className="text-slate-500">No memory entries yet.</p>
        ) : (
          entries.map((entry) => (
            <div
              key={entry.id}
              className="flex items-start justify-between gap-2 rounded border border-slate-200 bg-white p-2 dark:border-slate-800 dark:bg-slate-900"
            >
              <div>
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase dark:bg-slate-800">
                  {entry.kind}
                </span>{" "}
                <span className="text-[10px] text-slate-500">({entry.status})</span>
                <p className="mt-1 text-slate-800 dark:text-slate-100">{entry.text}</p>
              </div>
              {entry.status === "proposed" && (
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    aria-label="Accept memory"
                    onClick={() => void handleAccept(entry.id)}
                    className="rounded bg-emerald-600 p-1 text-white hover:bg-emerald-700"
                  >
                    <Check className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    aria-label="Reject memory"
                    onClick={() => void handleReject(entry.id)}
                    className="rounded bg-rose-600 p-1 text-white hover:bg-rose-700"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              )}
            </div>
          ))
        )}
      </div>

      <div className="mt-2 border-t border-slate-200 pt-2 dark:border-slate-800">
        <div className="mb-1.5 font-semibold text-slate-700 dark:text-slate-200">
          Pinned Context ({pins.length})
        </div>
        {pins.length === 0 ? (
          <p className="text-slate-500">No pinned files.</p>
        ) : (
          <div className="space-y-1">
            {pins.map((pin) => (
              <div
                key={pin.id}
                className="flex items-center justify-between rounded border border-slate-200 bg-slate-50 px-2 py-1 dark:border-slate-800 dark:bg-slate-900"
              >
                <span className="font-mono text-[11px]">
                  {pin.path}
                  {pin.start_line ? `:${pin.start_line}-${pin.end_line ?? "EOF"}` : ""}
                </span>
                <button
                  type="button"
                  aria-label="Remove pin"
                  onClick={() => void handleUnpin(pin.id)}
                  className="text-slate-500 hover:text-rose-600"
                >
                  <PinOff className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
