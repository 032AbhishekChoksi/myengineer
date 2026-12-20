import { useEffect, useRef, useState } from "react";
import { ShieldAlert } from "lucide-react";
import type { PendingApprovalItem } from "../realtime/types";

interface ApprovalBannerProps {
  approval: PendingApprovalItem;
  onDecide: (decision: "approve" | "deny", reason?: string) => Promise<void>;
}

export function ApprovalBanner({ approval, onDecide }: ApprovalBannerProps) {
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const approveBtnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    approveBtnRef.current?.focus();
  }, [approval.approvalId]);

  const handle = async (decision: "approve" | "deny") => {
    setSubmitting(true);
    try {
      await onDecide(decision, reason.trim() || undefined);
      setReason("");
    } finally {
      setSubmitting(false);
    }
  };

  const commandOrArgs =
    approval.toolName === "run_command" && typeof approval.args.command === "string"
      ? approval.args.command
      : JSON.stringify(approval.args, null, 2);

  return (
    <div
      role="alertdialog"
      aria-labelledby="approval-title"
      aria-describedby="approval-desc"
      className="mx-4 my-2 rounded-lg border-2 border-amber-400 bg-amber-50 p-4 shadow-sm dark:border-amber-600 dark:bg-amber-950/60"
    >
      <div className="flex items-start gap-3">
        <ShieldAlert
          className="mt-0.5 h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 id="approval-title" className="text-sm font-semibold text-amber-900 dark:text-amber-100">
              Approval Required: {approval.toolName}
            </h3>
            <span className="rounded bg-amber-200 px-1.5 py-0.5 text-[11px] font-medium uppercase text-amber-900 dark:bg-amber-900 dark:text-amber-100">
              {approval.risk}
            </span>
          </div>
          <p id="approval-desc" className="text-xs text-amber-800 dark:text-amber-200">
            {approval.reason || "This action requires your explicit approval before executing."}
          </p>
          <pre className="max-h-32 overflow-auto rounded bg-slate-900 p-2.5 text-xs text-slate-100">
            {commandOrArgs}
          </pre>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Optional reason or guidance..."
              aria-label="Approval reason"
              className="min-w-[200px] flex-1 rounded border border-amber-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 dark:border-amber-700 dark:bg-slate-900 dark:text-slate-100"
            />
            <button
              ref={approveBtnRef}
              type="button"
              disabled={submitting}
              onClick={() => void handle("approve")}
              className="rounded bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
            >
              Approve
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={() => void handle("deny")}
              className="rounded bg-red-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-700 disabled:opacity-50"
            >
              Deny
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
