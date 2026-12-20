import { useEffect, useState } from "react";
import { AlertTriangle, BookOpen, Globe } from "lucide-react";
import { apiClient } from "../api/client";
import { SanitizedMarkdown } from "./SanitizedMarkdown";

interface SourceItem {
  id: string;
  url: string;
  title: string;
  domain: string;
  quality_score: number;
  flags: string[];
  extraction_method: string;
  chunk_count: number;
}

interface SourceDetail {
  id: string;
  url: string;
  title: string;
  domain: string;
  chunks: { idx: number; text: string; token_count: number }[];
}

interface ResearchNoteItem {
  id: string;
  question: string;
  confidence: number;
  notes: {
    answer_summary?: string;
    key_points?: { point: string; source_ids: string[]; excerpt: string }[];
  };
}

interface SourcesPanelProps {
  taskId: string | null;
  sourcesCount: number;
}

export function SourcesPanel({ taskId, sourcesCount }: SourcesPanelProps) {
  const [sources, setSources] = useState<SourceItem[]>([]);
  const [notes, setNotes] = useState<ResearchNoteItem[]>([]);
  const [selected, setSelected] = useState<SourceDetail | null>(null);

  useEffect(() => {
    if (!taskId) {
      setSources([]);
      setNotes([]);
      setSelected(null);
      return;
    }
    void fetch(`/api/tasks/${taskId}/sources`)
      .then((r) => (r.ok ? r.json() : []))
      .then((data: SourceItem[]) => setSources(data))
      .catch(() => {});
    void fetch(`/api/tasks/${taskId}/research`)
      .then((r) => (r.ok ? r.json() : []))
      .then((data: ResearchNoteItem[]) => setNotes(data))
      .catch(() => {});
  }, [taskId, sourcesCount]);

  const openSource = async (sid: string) => {
    if (!taskId) return;
    const r = await fetch(`/api/tasks/${taskId}/sources/${sid}`);
    if (r.ok) {
      setSelected((await r.json()) as SourceDetail);
    }
  };

  if (!taskId || (sources.length === 0 && notes.length === 0)) {
    return (
      <div className="flex h-full items-center justify-center p-4 text-xs text-slate-500">
        No web sources or research notes for this task yet.
      </div>
    );
  }

  // Keep apiClient referenced for future typed client calls
  void apiClient;

  return (
    <div className="flex h-full min-h-0 text-xs">
      <div className="w-64 shrink-0 overflow-y-auto border-r border-slate-200 p-2 dark:border-slate-800">
        <div className="mb-2 px-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
          Sources ({sources.length})
        </div>
        <ul className="space-y-1.5">
          {sources.map((src, i) => {
            const letter = (src.domain[0] || "S").toUpperCase();
            return (
              <li key={src.id}>
                <button
                  type="button"
                  onClick={() => void openSource(src.id)}
                  className={`flex w-full items-start gap-2 rounded p-2 text-left hover:bg-slate-100 dark:hover:bg-slate-800 ${
                    selected?.id === src.id ? "bg-indigo-50 dark:bg-indigo-950/50" : ""
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-200 text-[11px] font-bold text-slate-700 dark:bg-slate-700 dark:text-slate-200"
                  >
                    {letter}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">
                      [S{i + 1}] {src.title || src.domain}
                    </div>
                    <div className="flex items-center gap-1.5 text-[10px] text-slate-500">
                      <Globe className="h-2.5 w-2.5" aria-hidden="true" />
                      <span className="truncate">{src.domain}</span>
                      <span>· q={src.quality_score.toFixed(2)}</span>
                    </div>
                    {src.flags.length > 0 && (
                      <div className="mt-1 inline-flex items-center gap-1 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800 dark:bg-amber-950 dark:text-amber-200">
                        <AlertTriangle className="h-2.5 w-2.5" aria-hidden="true" />
                        Flagged: {src.flags[0]}
                      </div>
                    )}
                  </div>
                </button>
              </li>
            );
          })}
        </ul>
      </div>

      <div className="min-w-0 flex-1 overflow-y-auto p-3 space-y-4">
        {notes.map((n) => (
          <div
            key={n.id}
            className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 dark:border-slate-800 dark:bg-slate-900/50"
          >
            <div className="mb-1 flex items-center gap-1.5 font-semibold">
              <BookOpen className="h-3.5 w-3.5 text-indigo-500" aria-hidden="true" />
              <span>{n.question}</span>
            </div>
            {n.notes.answer_summary && (
              <SanitizedMarkdown content={n.notes.answer_summary} />
            )}
            {(n.notes.key_points ?? []).length > 0 && (
              <ul className="mt-2 space-y-1.5">
                {(n.notes.key_points ?? []).map((kp, idx) => (
                  <li key={idx} className="rounded bg-white p-2 dark:bg-slate-950/60">
                    <div>{kp.point}</div>
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      {kp.source_ids.map((sid) => {
                        const sIdx = Number.parseInt(sid.replace(/\D/g, ""), 10) - 1;
                        const target = sources[sIdx];
                        return (
                          <button
                            key={sid}
                            type="button"
                            onClick={() => target && void openSource(target.id)}
                            className="rounded bg-indigo-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-800 hover:bg-indigo-200 dark:bg-indigo-900 dark:text-indigo-200"
                          >
                            [{sid}]
                          </button>
                        );
                      })}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}

        {selected && (
          <div className="space-y-2 border-t border-slate-200 pt-3 dark:border-slate-800">
            <div className="flex items-center justify-between">
              <span className="font-semibold">{selected.title || selected.url}</span>
              <a
                href={selected.url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-indigo-600 underline"
              >
                Open external ↗
              </a>
            </div>
            {selected.chunks.map((ch) => (
              <div
                key={ch.idx}
                className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-950"
              >
                <div className="mb-1 text-[10px] font-semibold text-slate-400">
                  Chunk {ch.idx} ({ch.token_count} tok)
                </div>
                <SanitizedMarkdown content={ch.text} />
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
