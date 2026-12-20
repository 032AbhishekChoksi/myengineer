import { useEffect, useRef, useState } from "react";
import { FinalGateCard } from "./FinalGateCard";
import {
  ArrowDown,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Loader2,
  RotateCcw,
  Send,
  Settings2,
  XCircle,
} from "lucide-react";
import type { ModelInfo, TaskBudgets } from "../api/types";
import type { TaskViewState, TimelineStep, ToolCallItem } from "../realtime/types";

interface AgentTimelineProps {
  taskState: TaskViewState;
  models: ModelInfo[];
  selectedModel: string;
  onSelectModel: (modelId: string) => void;
  onStartTask: (goal: string, budgets?: TaskBudgets) => Promise<void>;
  onRerunWithIntent?: (goal: string, forcedIntent: string) => Promise<void>;
  onQueueNote?: (content: string) => Promise<void>;
  onRollback?: (toStep: number) => Promise<void>;
  isProjectRunning: boolean;
  disabled: boolean;
}

function ToolCallRow({ item }: { item: ToolCallItem }) {
  const [expanded, setExpanded] = useState(false);

  const statusIcon = {
    running: <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-500" aria-hidden="true" />,
    succeeded: <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />,
    failed: <XCircle className="h-3.5 w-3.5 text-red-500" aria-hidden="true" />,
    awaiting_approval: <Clock className="h-3.5 w-3.5 text-amber-500" aria-hidden="true" />,
  }[item.status];

  const argsSummary = Object.entries(item.args)
    .map(([k, v]) => `${k}=${typeof v === "string" ? v.slice(0, 40) : JSON.stringify(v)}`)
    .join(", ");

  const outputText = item.output || item.contentPreview || "";

  return (
    <div className="rounded border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-950/60">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-slate-50 dark:hover:bg-slate-900"
      >
        <div className="flex min-w-0 items-center gap-2">
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
          )}
          {statusIcon}
          <span className="font-mono font-semibold text-slate-800 dark:text-slate-100">
            {item.toolName}
          </span>
          {argsSummary && (
            <span className="truncate font-mono text-[11px] text-slate-500">{argsSummary}</span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2 text-[11px] text-slate-500">
          {item.commitSha && (
            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono dark:bg-slate-800">
              {item.commitSha.slice(0, 7)}
            </span>
          )}
          {item.durationMs !== undefined && <span className="tabular-nums">{item.durationMs}ms</span>}
        </div>
      </button>
      {expanded && (
        <div className="border-t border-slate-200 p-2.5 text-xs dark:border-slate-800">
          <div className="mb-1.5 text-[11px] font-medium text-slate-500">Arguments</div>
          <pre className="mb-2 max-h-32 overflow-auto rounded bg-slate-100 p-2 font-mono text-[11px] dark:bg-slate-900">
            {JSON.stringify(item.args, null, 2)}
          </pre>
          {outputText && (
            <>
              <div className="mb-1 text-[11px] font-medium text-slate-500">Output</div>
              <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-100">
                {outputText}
              </pre>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function StepCard({
  step,
  canRollback,
  onRollback,
}: {
  step: TimelineStep;
  canRollback: boolean;
  onRollback?: (toStep: number) => void;
}) {
  const [collapsed, setCollapsed] = useState(false);

  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-3 dark:border-slate-800 dark:bg-slate-900/50">
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => setCollapsed((v) => !v)}
          className="flex items-center gap-1.5 text-xs font-semibold text-slate-700 dark:text-slate-200"
        >
          {collapsed ? (
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          <span>Step {step.step}</span>
        </button>
        {canRollback && onRollback && (
          <button
            type="button"
            onClick={() => onRollback(step.step)}
            className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-slate-500 hover:bg-slate-200 dark:hover:bg-slate-800"
            title={`Rollback workspace to step ${step.step}`}
          >
            <RotateCcw className="h-3 w-3" aria-hidden="true" />
            Rollback
          </button>
        )}
      </div>

      {!collapsed && (
        <div className="mt-2 space-y-2">
          {step.thoughtText && (
            <div className="whitespace-pre-wrap text-xs leading-relaxed text-slate-700 dark:text-slate-300">
              {step.thoughtText}
            </div>
          )}
          {step.toolCalls.length > 0 && (
            <div className="space-y-1.5">
              {step.toolCalls.map((tc) => (
                <ToolCallRow key={tc.toolCallId} item={tc} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function AgentTimeline({
  taskState,
  models,
  selectedModel,
  onSelectModel,
  onStartTask,
  onRerunWithIntent,
  onQueueNote,
  onRollback,
  isProjectRunning,
  disabled,
}: AgentTimelineProps) {
  const [goalInput, setGoalInput] = useState("");
  const [noteInput, setNoteInput] = useState("");
  const [showBudgets, setShowBudgets] = useState(false);
  const [maxSteps, setMaxSteps] = useState("40");
  const [starting, setStarting] = useState(false);
  const [autoScroll, setAutoScroll] = useState(true);
  const [confirmRollbackStep, setConfirmRollbackStep] = useState<number | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  // Windowed rendering for large timelines (>= 10,000 events)
  const visibleSteps =
    taskState.steps.length > 150 ? taskState.steps.slice(-150) : taskState.steps;
  const hiddenStepsCount = taskState.steps.length - visibleSteps.length;

  useEffect(() => {
    if (!autoScroll || !scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [taskState.steps, taskState.finalSummary, autoScroll]);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    setAutoScroll(nearBottom);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = goalInput.trim();
    if (!trimmed || isProjectRunning || disabled) return;
    setStarting(true);
    try {
      const parsedMaxSteps = Number.parseInt(maxSteps, 10);
      await onStartTask(
        trimmed,
        Number.isFinite(parsedMaxSteps) && parsedMaxSteps > 0
          ? { max_steps: parsedMaxSteps }
          : undefined,
      );
      setGoalInput("");
      setAutoScroll(true);
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="relative flex h-full flex-col">
      {/* Timeline body */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="flex-1 space-y-3 overflow-y-auto p-4"
        aria-label="Agent timeline"
      >
        {!taskState.taskId && (
          <div className="flex h-full flex-col items-center justify-center text-center text-slate-500">
            <p className="text-sm font-medium">Start an agent task below</p>
            <p className="mt-1 max-w-sm text-xs">
              Describe what you want built, fixed, or tested. Watch live thoughts, commands, and
              file diffs stream in real time.
            </p>
          </div>
        )}

        {taskState.taskId && (
          <div className="rounded-lg border border-blue-200 bg-blue-50/60 px-3.5 py-2.5 text-sm dark:border-blue-900 dark:bg-blue-950/30">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-wide text-blue-700 dark:text-blue-300">
                  Goal
                </span>
                {taskState.route && (
                  <span
                    title={taskState.route.rationale}
                    className="rounded-full bg-indigo-100 px-2 py-0.5 text-[10px] font-semibold uppercase text-indigo-800 dark:bg-indigo-900 dark:text-indigo-200"
                  >
                    {taskState.route.intent}
                  </span>
                )}
              </div>
              {taskState.route && onRerunWithIntent && !isProjectRunning && (
                <select
                  aria-label="Re-run with different intent"
                  defaultValue=""
                  onChange={(e) => {
                    const val = e.target.value;
                    if (val) {
                      void onRerunWithIntent(taskState.goal, val);
                      e.target.value = "";
                    }
                  }}
                  className="rounded border border-blue-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-700 dark:border-blue-800 dark:bg-slate-900 dark:text-slate-200"
                >
                  <option value="">Wrong intent? Re-run as...</option>
                  <option value="build">build</option>
                  <option value="add_feature">add_feature</option>
                  <option value="fix_bug">fix_bug</option>
                  <option value="run_or_test">run_or_test</option>
                  <option value="explain">explain</option>
                  <option value="research">research</option>
                </select>
              )}
            </div>
            <div className="mt-0.5 text-slate-900 dark:text-slate-100">{taskState.goal}</div>
            {taskState.route?.rationale && (
              <div className="mt-1 text-[11px] text-slate-500">{taskState.route.rationale}</div>
            )}
            {taskState.planSteps.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-blue-200/70 pt-1.5 text-[11px] dark:border-blue-900/60">
                <span className="font-medium text-slate-600 dark:text-slate-300">
                  Plan v{taskState.planVersion}:
                </span>
                {taskState.planSteps.map((ps) => (
                  <span
                    key={ps.id}
                    className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                      ps.status === "done"
                        ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"
                        : ps.status === "in_progress"
                          ? "bg-blue-200 text-blue-900 dark:bg-blue-900 dark:text-blue-100"
                          : ps.status === "failed"
                            ? "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200"
                            : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                    }`}
                  >
                    {ps.id}:{ps.status}
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {taskState.userNotes.length > 0 && (
          <div className="space-y-1">
            {taskState.userNotes.map((n) => (
              <div
                key={n.id}
                className="flex items-center justify-between rounded border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs dark:border-slate-800 dark:bg-slate-900"
              >
                <span>Note: {n.content}</span>
                <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] uppercase dark:bg-slate-800">
                  {n.status}
                </span>
              </div>
            ))}
          </div>
        )}

        {hiddenStepsCount > 0 && (
          <div className="rounded bg-slate-100 px-3 py-1.5 text-center text-xs text-slate-500 dark:bg-slate-900">
            Showing latest 150 steps ({hiddenStepsCount} earlier steps collapsed for performance)
          </div>
        )}

        {visibleSteps.map((step) => (
          <StepCard
            key={step.step}
            step={step}
            canRollback={!isProjectRunning && Boolean(onRollback)}
            onRollback={(s) => setConfirmRollbackStep(s)}
          />
        ))}

        {taskState.budgetWarning && (
          <div
            role="status"
            className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
          >
            {taskState.budgetWarning}
          </div>
        )}

        {taskState.error && (
          <div
            role="alert"
            className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200"
          >
            {taskState.error}
          </div>
        )}

        <FinalGateCard
          finalGate={taskState.finalGate}
          failureReport={taskState.failureReport}
        />

        {taskState.finalSummary && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 p-3.5 text-sm dark:border-emerald-900 dark:bg-emerald-950/30">
            <div className="text-xs font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-300">
              Summary
            </div>
            <div className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-slate-800 dark:text-slate-100">
              {taskState.finalSummary}
            </div>
          </div>
        )}
      </div>

      {!autoScroll && (
        <button
          type="button"
          onClick={() => {
            setAutoScroll(true);
            if (scrollRef.current) {
              scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
            }
          }}
          className="absolute bottom-28 right-6 inline-flex items-center gap-1 rounded-full bg-slate-800 px-3 py-1.5 text-xs font-medium text-white shadow-md hover:bg-slate-700"
        >
          <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
          Jump to latest
        </button>
      )}

      {/* Rollback confirmation dialog */}
      {confirmRollbackStep !== null && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="rollback-dialog-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
        >
          <div className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-4 shadow-xl dark:border-slate-700 dark:bg-slate-900">
            <h3 id="rollback-dialog-title" className="text-sm font-semibold">
              Rollback workspace to Step {confirmRollbackStep}?
            </h3>
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
              This will run git reset --hard to the snapshot from step {confirmRollbackStep}.
              Uncommitted changes after that step will be lost.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmRollbackStep(null)}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs dark:border-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const step = confirmRollbackStep;
                  setConfirmRollbackStep(null);
                  if (step !== null && onRollback) {
                    void onRollback(step);
                  }
                }}
                className="rounded bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-700"
              >
                Confirm Rollback
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Goal / mid-task note input bar */}
      {isProjectRunning && onQueueNote ? (
        <div className="flex items-center gap-2 border-t border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-950">
          <input
            type="text"
            value={noteInput}
            onChange={(e) => setNoteInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && noteInput.trim()) {
                e.preventDefault();
                const val = noteInput.trim();
                setNoteInput("");
                void onQueueNote(val);
              }
            }}
            placeholder="Send a mid-task note (delivered at next step boundary)..."
            aria-label="Mid-task note"
            className="flex-1 rounded-md border border-slate-300 bg-transparent px-3 py-1.5 text-xs dark:border-slate-700"
          />
          <button
            type="button"
            disabled={!noteInput.trim()}
            onClick={() => {
              const val = noteInput.trim();
              if (!val) return;
              setNoteInput("");
              void onQueueNote(val);
            }}
            className="rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            Queue Note
          </button>
        </div>
      ) : (
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="border-t border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-950"
        >
        {showBudgets && (
          <div className="mb-2 flex items-center gap-3 text-xs">
            <label className="flex items-center gap-1.5">
              <span className="text-slate-500">Max steps:</span>
              <input
                type="number"
                min={1}
                max={200}
                value={maxSteps}
                onChange={(e) => setMaxSteps(e.target.value)}
                className="w-16 rounded border border-slate-300 bg-transparent px-2 py-0.5 dark:border-slate-700"
              />
            </label>
          </div>
        )}
        <div className="flex items-end gap-2">
          <div className="flex-1 space-y-1.5">
            <textarea
              rows={2}
              value={goalInput}
              onChange={(e) => setGoalInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void handleSubmit(e);
                }
              }}
              disabled={disabled || isProjectRunning}
              placeholder={
                disabled
                  ? "Select or create a project first..."
                  : isProjectRunning
                    ? "Agent task is running..."
                    : "Describe a coding task (Enter to start, Shift+Enter for newline)..."
              }
              aria-label="Task goal"
              className="w-full resize-none rounded-md border border-slate-300 bg-transparent px-3 py-2 text-sm focus:border-blue-500 focus:outline-none disabled:opacity-60 dark:border-slate-700"
            />
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <select
                  aria-label="Select model"
                  value={selectedModel}
                  onChange={(e) => onSelectModel(e.target.value)}
                  className="rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
                >
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name} ({m.provider})
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => setShowBudgets((v) => !v)}
                  className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
                  title="Task budget settings"
                >
                  <Settings2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Budgets
                </button>
              </div>
              <button
                type="submit"
                disabled={disabled || isProjectRunning || starting || !goalInput.trim()}
                className="inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" aria-hidden="true" />
                {starting ? "Starting..." : "Run Task"}
              </button>
            </div>
          </div>
        </div>
      </form>
      )}
    </div>
  );
}
