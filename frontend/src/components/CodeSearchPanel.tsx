import { useEffect, useState } from "react";
import { Pin, RefreshCw, Search } from "lucide-react";
import { apiClient } from "../api/client";
import type { CodeSearchHit, IndexStatusItem } from "../api/types";

interface CodeSearchPanelProps {
  projectId: string | null;
}

export function CodeSearchPanel({ projectId }: CodeSearchPanelProps) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"auto" | "lexical" | "semantic" | "symbol">("auto");
  const [hits, setHits] = useState<CodeSearchHit[]>([]);
  const [status, setStatus] = useState<IndexStatusItem | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!projectId) return;
    apiClient.getIndexStatus(projectId).then(setStatus).catch(() => undefined);
  }, [projectId]);

  const handleRebuild = async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const st = await apiClient.rebuildIndex(projectId, "all");
      setStatus(st);
    } finally {
      setLoading(false);
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!projectId || !query.trim()) return;
    setLoading(true);
    try {
      const res = await apiClient.searchProjectCode(projectId, query.trim(), mode);
      setHits(res);
    } finally {
      setLoading(false);
    }
  };

  const handlePin = async (hit: CodeSearchHit) => {
    if (!projectId) return;
    await apiClient.createPin(projectId, hit.path, hit.start_line, hit.end_line);
  };

  return (
    <div className="flex h-full flex-col gap-3 overflow-auto p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2 dark:border-slate-800">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-slate-800 dark:text-slate-100">Code Search</span>
          {status && (
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              Index: {status.state} ({status.files_done} files, emb={status.embedding_model})
            </span>
          )}
        </div>
        <button
          type="button"
          disabled={!projectId || loading}
          onClick={() => void handleRebuild()}
          className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          <RefreshCw className="h-3 w-3" aria-hidden="true" />
          Rebuild Index
        </button>
      </div>

      <form onSubmit={(e) => void handleSearch(e)} className="flex items-center gap-2">
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search symbols, identifiers, or concepts..."
          aria-label="Search code query"
          className="flex-1 rounded border border-slate-300 bg-transparent px-2.5 py-1.5 text-xs dark:border-slate-700"
        />
        <select
          aria-label="Search mode"
          value={mode}
          onChange={(e) => setMode(e.target.value as typeof mode)}
          className="rounded border border-slate-300 bg-white px-2 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="auto">Hybrid (auto)</option>
          <option value="lexical">Lexical</option>
          <option value="semantic">Semantic</option>
          <option value="symbol">Symbol</option>
        </select>
        <button
          type="submit"
          disabled={!projectId || loading}
          className="inline-flex items-center gap-1 rounded bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          <Search className="h-3.5 w-3.5" aria-hidden="true" />
          Search
        </button>
      </form>

      <div className="space-y-2">
        {hits.length === 0 ? (
          <p className="text-slate-500">Enter a query to search indexed code.</p>
        ) : (
          hits.map((hit, idx) => (
            <div
              key={`${hit.path}-${hit.start_line}-${idx}`}
              className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono font-semibold text-indigo-700 dark:text-indigo-300">
                  {hit.path}:{hit.start_line}-{hit.end_line}
                </span>
                <div className="flex items-center gap-2">
                  <span className="text-[10px] text-slate-500">
                    {hit.reason} ({hit.score.toFixed(4)})
                  </span>
                  <button
                    type="button"
                    onClick={() => void handlePin(hit)}
                    className="inline-flex items-center gap-1 rounded border border-slate-300 px-1.5 py-0.5 text-[10px] hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <Pin className="h-2.5 w-2.5" aria-hidden="true" />
                    Pin
                  </button>
                </div>
              </div>
              <pre className="mt-1.5 max-h-36 overflow-auto rounded bg-slate-50 p-2 font-mono text-[11px] dark:bg-slate-950">
                {hit.text}
              </pre>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
