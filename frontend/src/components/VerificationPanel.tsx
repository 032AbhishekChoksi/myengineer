import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Play, ShieldAlert, XCircle } from "lucide-react";
import { apiClient } from "../api/client";
import type { IntegrityFlagItem, VerificationRunItem } from "../api/types";
import type { DebugAttemptItem, VerificationSummaryItem } from "../realtime/types";

interface VerificationPanelProps {
  projectId: string | null;
  taskId: string | null;
  liveVerifications: VerificationSummaryItem[];
  debugAttempts: DebugAttemptItem[];
  onOpenFile?: (path: string) => void;
}

export function VerificationPanel({
  projectId,
  taskId,
  liveVerifications,
  debugAttempts,
  onOpenFile,
}: VerificationPanelProps) {
  const [runs, setRuns] = useState<VerificationRunItem[]>([]);
  const [flags, setFlags] = useState<IntegrityFlagItem[]>([]);
  const [filterFailed, setFilterFailed] = useState(false);
  const [runningManual, setRunningManual] = useState(false);
  const [manualResult, setManualResult] = useState<string | null>(null);

  useEffect(() => {
    if (!taskId) {
      setRuns([]);
      setFlags([]);
      return;
    }
    let cancelled = false;
    Promise.all([apiClient.listTaskVerifications(taskId), apiClient.listIntegrityFlags(taskId)])
      .then(([v, f]) => {
        if (!cancelled) {
          setRuns(v);
          setFlags(f);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [taskId, liveVerifications.length]);

  const handleManualVerify = async () => {
    if (!projectId) return;
    setRunningManual(true);
    setManualResult(null);
    try {
      const res = await apiClient.runManualVerify(projectId, "test");
      setManualResult(`Manual test run: ${String(res.status ?? "done")} (${String(res.summary ?? "")})`);
    } catch (err) {
      setManualResult(err instanceof Error ? err.message : "Manual verification failed");
    } finally {
      setRunningManual(false);
    }
  };

  const handleFlagDecision = async (flagId: string, decision: "approve" | "reject") => {
    if (!taskId) return;
    await apiClient.decideIntegrityFlag(taskId, flagId, decision);
    setFlags((prev) =>
      prev.map((f) => (f.id === flagId ? { ...f, status: decision === "approve" ? "approved" : "rejected" } : f)),
    );
  };

  const visibleRuns = filterFailed ? runs.filter((r) => r.status !== "passed") : runs;

  return (
    <div className="flex h-full flex-col gap-3 overflow-auto p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2 dark:border-slate-800">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-slate-800 dark:text-slate-100">Verification</span>
          <label className="inline-flex items-center gap-1 text-[11px] text-slate-600 dark:text-slate-400">
            <input
              type="checkbox"
              checked={filterFailed}
              onChange={(e) => setFilterFailed(e.target.checked)}
            />
            Failed only
          </label>
        </div>
        <button
          type="button"
          disabled={!projectId || runningManual}
          onClick={() => void handleManualVerify()}
          className="inline-flex items-center gap-1 rounded bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          <Play className="h-3 w-3" aria-hidden="true" />
          {runningManual ? "Running..." : "Run verification"}
        </button>
      </div>

      {manualResult && (
        <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-[11px] dark:border-slate-700 dark:bg-slate-900">
          {manualResult}
        </div>
      )}

      {flags.length > 0 && (
        <div className="space-y-2 rounded border border-amber-300 bg-amber-50/80 p-2.5 dark:border-amber-800 dark:bg-amber-950/30">
          <div className="flex items-center gap-1.5 font-semibold text-amber-800 dark:text-amber-200">
            <ShieldAlert className="h-4 w-4" aria-hidden="true" />
            Integrity Flags ({flags.length})
          </div>
          {flags.map((flag) => (
            <div
              key={flag.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded border border-amber-200 bg-white p-2 dark:border-amber-900 dark:bg-slate-900"
            >
              <div>
                <div className="font-medium text-slate-800 dark:text-slate-100">
                  [{flag.kind}] {flag.file_path} — <span className="uppercase">{flag.status}</span>
                </div>
                <div className="text-[11px] text-slate-600 dark:text-slate-400">{flag.detail}</div>
              </div>
              {flag.status === "flagged" && (
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleFlagDecision(flag.id, "approve")}
                    className="rounded bg-emerald-600 px-2 py-1 text-[11px] text-white hover:bg-emerald-700"
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleFlagDecision(flag.id, "reject")}
                    className="rounded bg-rose-600 px-2 py-1 text-[11px] text-white hover:bg-rose-700"
                  >
                    Reject
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {debugAttempts.length > 0 && (
        <div className="space-y-1.5">
          <div className="font-semibold text-slate-700 dark:text-slate-200">Debug Attempts</div>
          {debugAttempts.map((att) => (
            <div
              key={`${att.failureId}-${att.attemptNo}`}
              className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-slate-800 dark:bg-slate-900/60"
            >
              <div className="flex items-center justify-between">
                <span className="font-medium">
                  Attempt #{att.attemptNo} — {att.outcome}
                </span>
                {att.rolledBack && (
                  <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800 dark:bg-amber-900/40 dark:text-amber-300">
                    rolled back
                  </span>
                )}
              </div>
              {att.hypothesis && (
                <div className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-400">
                  Hypothesis: {att.hypothesis}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="space-y-2">
        {visibleRuns.length === 0 && liveVerifications.length === 0 ? (
          <p className="text-slate-500">No verification runs recorded yet.</p>
        ) : (
          visibleRuns.map((run) => (
            <div
              key={run.id}
              className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 font-medium">
                  {run.status === "passed" ? (
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                  ) : run.status === "failed" ? (
                    <XCircle className="h-3.5 w-3.5 text-rose-600" aria-hidden="true" />
                  ) : (
                    <AlertTriangle className="h-3.5 w-3.5 text-amber-600" aria-hidden="true" />
                  )}
                  <span>
                    {run.kind}: {run.command}
                  </span>
                </div>
                <span className="text-[11px] text-slate-500">
                  {run.status.toUpperCase()} • {run.summary} ({run.duration_ms} ms)
                </span>
              </div>
              {run.failures.length > 0 && (
                <div className="mt-2 space-y-1.5 border-t border-slate-100 pt-2 dark:border-slate-800">
                  {run.failures.map((fail) => (
                    <div
                      key={fail.id}
                      className="rounded bg-rose-50/70 p-2 text-[11px] dark:bg-rose-950/30"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-rose-800 dark:text-rose-200">
                          {fail.name} ({fail.category})
                        </span>
                        {fail.file && onOpenFile && (
                          <button
                            type="button"
                            onClick={() => onOpenFile(fail.file!)}
                            className="text-indigo-600 underline dark:text-indigo-400"
                          >
                            {fail.file}
                            {fail.line ? `:${fail.line}` : ""}
                          </button>
                        )}
                      </div>
                      <pre className="mt-1 whitespace-pre-wrap font-mono text-[11px] text-slate-700 dark:text-slate-300">
                        {fail.message}
                      </pre>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
