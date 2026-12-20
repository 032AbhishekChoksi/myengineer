import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react";
import type { FinalGateInfo } from "../realtime/types";

interface FinalGateCardProps {
  finalGate: FinalGateInfo | null;
  failureReport: Record<string, unknown> | null;
}

export function FinalGateCard({ finalGate, failureReport }: FinalGateCardProps) {
  if (!finalGate && !failureReport) return null;

  return (
    <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-2.5 text-xs dark:border-slate-800 dark:bg-slate-900/70">
      {finalGate && (
        <div>
          <div className="flex items-center gap-1.5 font-semibold">
            {finalGate.passed ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />
            ) : (
              <XCircle className="h-4 w-4 text-rose-600" aria-hidden="true" />
            )}
            <span>Final Verification Gate: {finalGate.passed ? "PASSED" : "ISSUES DETECTED"}</span>
          </div>
          <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-slate-600 dark:text-slate-400">
            <span>Fixed: {finalGate.fixed}</span>
            <span>Still failing: {finalGate.stillFailing}</span>
            <span>New regressions: {finalGate.newFailures}</span>
            <span>Integrity flags: {finalGate.integrityFlags}</span>
          </div>
          {finalGate.selfReviewFindings.length > 0 && (
            <div className="mt-2 rounded border border-slate-200 bg-white p-2 dark:border-slate-800 dark:bg-slate-950">
              <div className="font-medium text-slate-700 dark:text-slate-200">
                Advisory Self-Review Findings
              </div>
              <ul className="mt-1 list-disc pl-4 text-[11px] text-slate-600 dark:text-slate-400">
                {finalGate.selfReviewFindings.map((f, i) => (
                  <li key={i}>{f}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {failureReport && (
        <div className="rounded border border-rose-300 bg-rose-50/70 p-2 dark:border-rose-900 dark:bg-rose-950/30">
          <div className="flex items-center gap-1.5 font-semibold text-rose-800 dark:text-rose-200">
            <AlertTriangle className="h-4 w-4" aria-hidden="true" />
            Failure Report
          </div>
          <div className="mt-1 text-[11px] text-rose-900 dark:text-rose-100">
            {String(failureReport.summary ?? "Debug attempts exhausted.")}
          </div>
        </div>
      )}
    </div>
  );
}
