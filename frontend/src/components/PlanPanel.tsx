import { useEffect, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Clock,
  Loader2,
  Plus,
  Trash2,
  XCircle,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type { PlanStep } from "../api/types";
import type { PlanHistoryItem } from "../realtime/types";

interface PlanPanelProps {
  taskId: string | null;
  steps: PlanStep[];
  planVersion: number;
  planHistory: PlanHistoryItem[];
  awaitingApproval: boolean;
  activeStepId: string | null;
}

export function PlanPanel({
  taskId,
  steps,
  planVersion,
  planHistory,
  awaitingApproval,
  activeStepId,
}: PlanPanelProps) {
  const [draftSteps, setDraftSteps] = useState<PlanStep[]>(steps);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [compareVersion, setCompareVersion] = useState<number | null>(null);

  useEffect(() => {
    setDraftSteps(steps);
  }, [steps, planVersion]);

  if (!taskId || (steps.length === 0 && planHistory.length === 0)) {
    return (
      <div className="flex h-full items-center justify-center p-4 text-xs text-slate-500">
        No execution plan for this task yet.
      </div>
    );
  }

  const moveStep = (idx: number, dir: -1 | 1) => {
    const target = idx + dir;
    if (target < 0 || target >= draftSteps.length) return;
    const copy = draftSteps.slice();
    const [item] = copy.splice(idx, 1);
    copy.splice(target, 0, item);
    setDraftSteps(copy);
  };

  const addStep = () => {
    const nextId = `s${draftSteps.length + 1}`;
    setDraftSteps([
      ...draftSteps,
      {
        id: nextId,
        title: "New step",
        description: "Describe what to do",
        kind: "implement",
        acceptance_criteria: ["Verify step output"],
        depends_on: draftSteps.length > 0 ? [draftSteps[draftSteps.length - 1].id] : [],
        complexity: "medium",
        status: "pending",
      },
    ]);
  };

  const handleSaveAndApprove = async () => {
    if (!taskId) return;
    setBusy(true);
    setValidationError(null);
    try {
      await apiClient.editTaskPlan(taskId, draftSteps);
      await apiClient.approveTaskPlan(taskId, true);
    } catch (err) {
      setValidationError(err instanceof ApiError ? err.message : "Failed to save plan");
    } finally {
      setBusy(false);
    }
  };

  const handleApproveOnly = async () => {
    if (!taskId) return;
    setBusy(true);
    setValidationError(null);
    try {
      await apiClient.approveTaskPlan(taskId, true);
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!taskId) return;
    setBusy(true);
    try {
      await apiClient.approveTaskPlan(taskId, false);
    } finally {
      setBusy(false);
    }
  };

  const statusIcon = (status: PlanStep["status"], isCurrent: boolean) => {
    if (status === "done") {
      return <CheckCircle2 className="h-4 w-4 text-emerald-500" aria-hidden="true" />;
    }
    if (status === "failed") {
      return <XCircle className="h-4 w-4 text-red-500" aria-hidden="true" />;
    }
    if (status === "in_progress" || isCurrent) {
      return <Loader2 className="h-4 w-4 animate-spin text-blue-500" aria-hidden="true" />;
    }
    return <Clock className="h-4 w-4 text-slate-400" aria-hidden="true" />;
  };

  const comparedPlan = planHistory.find((h) => h.version === compareVersion) ?? null;

  return (
    <div className="flex h-full flex-col overflow-y-auto p-3 text-xs">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2 dark:border-slate-800">
        <div>
          <span className="font-semibold">Execution Plan</span>
          {planVersion > 0 && (
            <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium dark:bg-slate-800">
              v{planVersion}
            </span>
          )}
        </div>
        {planHistory.length > 1 && (
          <select
            aria-label="Compare plan version"
            value={compareVersion ?? ""}
            onChange={(e) => setCompareVersion(e.target.value ? Number(e.target.value) : null)}
            className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">History ({planHistory.length} versions)</option>
            {planHistory.map((h) => (
              <option key={h.version} value={h.version}>
                v{h.version} ({h.createdBy})
              </option>
            ))}
          </select>
        )}
      </div>

      {awaitingApproval && (
        <div
          role="region"
          aria-label="Plan approval required"
          className="mb-3 rounded-lg border border-amber-300 bg-amber-50 p-3 dark:border-amber-700 dark:bg-amber-950/40"
        >
          <div className="font-semibold text-amber-900 dark:text-amber-100">
            Plan Review Required
          </div>
          <p className="mt-0.5 text-[11px] text-amber-800 dark:text-amber-200">
            Edit, reorder, or add steps below, then approve to begin execution.
          </p>
          {validationError && (
            <div role="alert" className="mt-2 rounded bg-red-100 p-2 text-red-800">
              {validationError}
            </div>
          )}
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSaveAndApprove()}
              className="rounded bg-emerald-600 px-3 py-1 font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
            >
              Save & Approve
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleApproveOnly()}
              className="rounded border border-emerald-600 px-3 py-1 font-semibold text-emerald-700 hover:bg-emerald-50 dark:text-emerald-300"
            >
              Approve As-Is
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleReject()}
              className="rounded bg-red-600 px-3 py-1 font-semibold text-white hover:bg-red-700 disabled:opacity-50"
            >
              Reject
            </button>
          </div>
        </div>
      )}

      {comparedPlan && (
        <div className="mb-3 rounded border border-indigo-200 bg-indigo-50/50 p-2.5 dark:border-indigo-900 dark:bg-indigo-950/30">
          <div className="mb-1 font-semibold">
            Snapshot v{comparedPlan.version} ({comparedPlan.createdBy})
            {comparedPlan.trigger ? ` — ${comparedPlan.trigger}` : ""}
          </div>
          <ul className="space-y-1">
            {comparedPlan.steps.map((s) => (
              <li key={s.id} className="text-[11px]">
                <span className="font-mono font-semibold">{s.id}</span> [{s.status}] {s.title}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="space-y-2">
        {(awaitingApproval ? draftSteps : steps).map((step, idx) => {
          const isCurrent = step.id === activeStepId;
          return (
            <div
              key={`${step.id}-${idx}`}
              className={`rounded-lg border p-2.5 ${
                isCurrent
                  ? "border-blue-400 bg-blue-50/50 dark:border-blue-700 dark:bg-blue-950/30"
                  : "border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900/50"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  {statusIcon(step.status, isCurrent)}
                  <span className="font-mono text-[11px] text-slate-500">{step.id}</span>
                  {awaitingApproval ? (
                    <input
                      type="text"
                      value={step.title}
                      onChange={(e) => {
                        const copy = draftSteps.slice();
                        copy[idx] = { ...step, title: e.target.value };
                        setDraftSteps(copy);
                      }}
                      className="min-w-0 flex-1 rounded border border-slate-300 bg-transparent px-1.5 py-0.5 font-semibold dark:border-slate-700"
                    />
                  ) : (
                    <span className="font-semibold text-slate-800 dark:text-slate-100">
                      {step.title}
                    </span>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] uppercase text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                    {step.kind}
                  </span>
                  {awaitingApproval && (
                    <>
                      <button
                        type="button"
                        aria-label={`Move ${step.id} up`}
                        onClick={() => moveStep(idx, -1)}
                        className="rounded p-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Move ${step.id} down`}
                        onClick={() => moveStep(idx, 1)}
                        className="rounded p-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Remove ${step.id}`}
                        onClick={() =>
                          setDraftSteps(draftSteps.filter((_, i) => i !== idx))
                        }
                        className="rounded p-0.5 text-red-500 hover:bg-red-50 dark:hover:bg-red-950"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </>
                  )}
                </div>
              </div>
              <p className="mt-1 text-[11px] text-slate-600 dark:text-slate-400">
                {step.description}
              </p>
              {step.acceptance_criteria.length > 0 && (
                <ul className="mt-1.5 list-disc pl-5 text-[11px] text-slate-500">
                  {step.acceptance_criteria.map((ac, i) => (
                    <li key={i}>{ac}</li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>

      {awaitingApproval && (
        <button
          type="button"
          onClick={addStep}
          className="mt-3 inline-flex items-center justify-center gap-1 rounded border border-dashed border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-900"
        >
          <Plus className="h-3.5 w-3.5" />
          Add Step
        </button>
      )}
    </div>
  );
}
