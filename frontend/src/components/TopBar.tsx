import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Loader2,
  Square,
  Wifi,
  WifiOff,
  XCircle,
} from "lucide-react";
import type { TaskStatus } from "../api/types";
import type { ConnectionState } from "../realtime/types";

interface TopBarProps {
  projectName: string | null;
  status: TaskStatus | null;
  startedAt: string | null;
  endedAt: string | null;
  inputTokens: number;
  outputTokens: number;
  costUsd: number;
  connectionState: ConnectionState;
  onStop: () => void;
}

function StatusBadge({ status }: { status: TaskStatus }) {
  const configs: Record<TaskStatus, { label: string; cls: string; icon: React.ReactNode }> = {
    queued: {
      label: "Queued",
      cls: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
      icon: <Clock className="h-3.5 w-3.5" aria-hidden="true" />,
    },
    running: {
      label: "Running",
      cls: "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200",
      icon: <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />,
    },
    waiting_approval: {
      label: "Awaiting Approval",
      cls: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200",
      icon: <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />,
    },
    completed: {
      label: "Completed",
      cls: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
      icon: <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />,
    },
    failed: {
      label: "Failed",
      cls: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
      icon: <XCircle className="h-3.5 w-3.5" aria-hidden="true" />,
    },
    cancelled: {
      label: "Cancelled",
      cls: "bg-slate-200 text-slate-800 dark:bg-slate-800 dark:text-slate-300",
      icon: <Square className="h-3.5 w-3.5" aria-hidden="true" />,
    },
    interrupted: {
      label: "Interrupted",
      cls: "bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-200",
      icon: <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />,
    },
  };
  const cfg = configs[status];
  return (
    <span
      role="status"
      aria-live="polite"
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${cfg.cls}`}
    >
      {cfg.icon}
      <span>{cfg.label}</span>
    </span>
  );
}

export function TopBar({
  projectName,
  status,
  startedAt,
  endedAt,
  inputTokens,
  outputTokens,
  costUsd,
  connectionState,
  onStop,
}: TopBarProps) {
  const [nowMs, setNowMs] = useState(() => Date.now());
  const isActive = status === "running" || status === "waiting_approval" || status === "queued";

  useEffect(() => {
    if (!isActive || !startedAt) return;
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [isActive, startedAt]);

  let elapsedStr = "0s";
  if (startedAt) {
    const startMs = new Date(startedAt).getTime();
    const endMs = endedAt ? new Date(endedAt).getTime() : nowMs;
    const secs = Math.max(0, Math.floor((endMs - startMs) / 1000));
    elapsedStr = secs >= 60 ? `${Math.floor(secs / 60)}m ${secs % 60}s` : `${secs}s`;
  }

  return (
    <header className="flex h-12 shrink-0 items-center justify-between border-b border-slate-200 bg-slate-50/70 px-4 dark:border-slate-800 dark:bg-slate-900/70">
      <div className="flex items-center gap-3 min-w-0">
        <span className="truncate text-sm font-semibold">
          {projectName ?? "Select a project"}
        </span>
        {status && <StatusBadge status={status} />}
        {connectionState === "reconnecting" && (
          <span
            role="status"
            aria-live="assertive"
            className="inline-flex items-center gap-1 rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-200"
          >
            <WifiOff className="h-3 w-3" aria-hidden="true" />
            Reconnecting…
          </span>
        )}
        {connectionState === "connected" && (
          <span className="inline-flex items-center gap-1 text-xs text-emerald-600 dark:text-emerald-400">
            <Wifi className="h-3 w-3" aria-hidden="true" />
            Live
          </span>
        )}
      </div>

      <div className="flex items-center gap-4 text-xs text-slate-600 dark:text-slate-300">
        <span title="Elapsed time" className="tabular-nums">
          {elapsedStr}
        </span>
        <span title="Token usage" className="tabular-nums">
          {(inputTokens + outputTokens).toLocaleString()} tok
        </span>
        <span title="Estimated cost" className="tabular-nums font-medium">
          ${costUsd.toFixed(4)}
        </span>
        {isActive && (
          <button
            type="button"
            onClick={onStop}
            className="inline-flex items-center gap-1 rounded-md bg-red-600 px-3 py-1 text-xs font-medium text-white hover:bg-red-700 focus:outline-none focus:ring-2 focus:ring-red-500"
          >
            <Square className="h-3 w-3" aria-hidden="true" />
            Stop
          </button>
        )}
      </div>
    </header>
  );
}
