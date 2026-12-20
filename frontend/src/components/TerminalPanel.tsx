import { useEffect, useRef, useState } from "react";
import { Terminal as TerminalIcon, Trash2 } from "lucide-react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import type { TerminalCommandEntry } from "../realtime/types";

interface TerminalPanelProps {
  entries: TerminalCommandEntry[];
}

export function TerminalPanel({ entries }: TerminalPanelProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const writtenCountsRef = useRef<Record<string, { headerWritten: boolean; chunkCount: number }>>({});
  const [cleared, setCleared] = useState(false);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    try {
      const term = new Terminal({
        disableStdin: true,
        convertEol: true,
        scrollback: 5000,
        fontSize: 12,
        fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
        theme: {
          background: "#0f172a",
          foreground: "#e2e8f0",
        },
      });
      const fit = new FitAddon();
      term.loadAddon(fit);
      term.open(el);
      fit.fit();
      termRef.current = term;
      fitRef.current = fit;

      const ro = new ResizeObserver(() => {
        try {
          fit.fit();
        } catch {
          // Ignore resize errors when hidden
        }
      });
      ro.observe(el);

      return () => {
        ro.disconnect();
        term.dispose();
        termRef.current = null;
        fitRef.current = null;
        writtenCountsRef.current = {};
      };
    } catch {
      // Graceful fallback in jsdom / headless test environments without canvas
      return undefined;
    }
  }, []);

  // Batch terminal writes via requestAnimationFrame to prevent UI jank on high throughput
  useEffect(() => {
    const term = termRef.current;
    if (!term || cleared) return;

    const raf = requestAnimationFrame(() => {
      for (const entry of entries) {
        const tracker = writtenCountsRef.current[entry.toolCallId] ?? {
          headerWritten: false,
          chunkCount: 0,
        };
        if (!tracker.headerWritten) {
          term.writeln(`\x1b[1;36m$ ${entry.command || "(command)"}\x1b[0m`);
          tracker.headerWritten = true;
        }
        if (entry.chunks.length > tracker.chunkCount) {
          const pending = entry.chunks.slice(tracker.chunkCount).join("");
          term.write(pending);
          tracker.chunkCount = entry.chunks.length;
        }
        writtenCountsRef.current[entry.toolCallId] = tracker;
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [entries, cleared]);

  const handleClear = () => {
    termRef.current?.clear();
    setCleared(true);
  };

  return (
    <div className="flex h-full flex-col bg-slate-900 text-slate-100">
      <div className="flex items-center justify-between border-b border-slate-800 px-3 py-1.5 text-xs">
        <div className="flex items-center gap-2 text-slate-300">
          <TerminalIcon className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Sandbox Terminal (read-only)</span>
          <span className="text-slate-500">({entries.length} commands)</span>
        </div>
        <button
          type="button"
          onClick={handleClear}
          className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs text-slate-300 hover:bg-slate-800"
        >
          <Trash2 className="h-3 w-3" aria-hidden="true" />
          Clear
        </button>
      </div>
      <div ref={containerRef} className="min-h-0 flex-1 p-2" data-testid="xterm-container" />
      {entries.length === 0 && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center text-xs text-slate-500">
          Command output will stream here when the agent runs commands.
        </div>
      )}
    </div>
  );
}
