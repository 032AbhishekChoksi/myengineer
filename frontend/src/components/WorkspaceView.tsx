import { useEffect, useState } from "react";
import {
  Activity,
  BookOpen,
  Brain,
  Code2,
  FileDiff,
  Globe,
  ListChecks,
  Map as MapIcon,
  Search,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import { apiClient } from "../api/client";
import { ProjectSocket } from "../realtime/projectSocket";
import { useTaskStream } from "../realtime/useTaskStream";
import { useAppStore } from "../store/useAppStore";
import { AgentTimeline } from "./AgentTimeline";
import { ApprovalBanner } from "./ApprovalBanner";
import { BrowserPanel } from "./BrowserPanel";
import { ChangesPanel } from "./ChangesPanel";
import { ClarificationCard } from "./ClarificationCard";
import { CodeSearchPanel } from "./CodeSearchPanel";
import { ContextMeterAndInspector } from "./ContextInspectorModal";
import { ErrorBoundary } from "./ErrorBoundary";
import { FileTreeEditor } from "./FileTreeEditor";
import { MemoryPanel } from "./MemoryPanel";
import { PlanPanel } from "./PlanPanel";
import { ProcessesPanel } from "./ProcessesPanel";
import { RepoMapPanel } from "./RepoMapPanel";
import { SourcesPanel } from "./SourcesPanel";
import { TerminalPanel } from "./TerminalPanel";
import { TopBar } from "./TopBar";
import { VerificationPanel } from "./VerificationPanel";

type RightTab =
  | "files"
  | "plan"
  | "terminal"
  | "changes"
  | "verify"
  | "processes"
  | "search"
  | "repomap"
  | "memory"
  | "sources"
  | "browser";

export function WorkspaceView() {
  const {
    projects,
    activeProjectId,
    tasksByProject,
    activeTaskIdByProject,
    models,
    selectedModel,
    theme,
    setSelectedModel,
    fetchTasks,
    startTask,
    cancelTask,
    decideApproval,
    rollbackTask,
  } = useAppStore();

  const [rightTab, setRightTab] = useState<RightTab>("files");
  const [filesRefreshToken, setFilesRefreshToken] = useState(0);

  const activeProject = projects.find((p) => p.id === activeProjectId) ?? null;
  const activeTasks = activeProjectId ? (tasksByProject[activeProjectId] ?? []) : [];
  const activeTaskId = activeProjectId ? (activeTaskIdByProject[activeProjectId] ?? null) : null;
  const activeTask = activeTasks.find((t) => t.id === activeTaskId) ?? null;

  const { state: taskState, connectionState } = useTaskStream(activeTaskId);

  const isTaskRunning =
    taskState.taskId !== null &&
    (taskState.status === "running" ||
      taskState.status === "waiting_approval" ||
      taskState.status === "queued");

  const { defaultLayout, onLayoutChanged } = useDefaultLayout({
    id: "myengineer-workspace-split",
    storage: typeof window !== "undefined" ? window.localStorage : undefined,
  });

  // Subscribe to project-level channel for live file tree and task list updates
  useEffect(() => {
    if (!activeProjectId) return;
    const sock = new ProjectSocket(activeProjectId, (frame) => {
      if (frame.type === "files_changed") {
        setFilesRefreshToken((n) => n + 1);
      } else if (frame.type === "task_status_changed") {
        void fetchTasks(activeProjectId);
      }
    });
    sock.connect();
    return () => sock.close();
  }, [activeProjectId, fetchTasks]);

  // Also refresh file tree when file_changed events arrive on the active task
  useEffect(() => {
    if (taskState.fileChanges.length > 0) {
      setFilesRefreshToken((n) => n + 1);
    }
  }, [taskState.fileChanges.length]);

  const effectiveStatus = taskState.taskId ? taskState.status : (activeTask?.status ?? null);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <TopBar
        projectName={activeProject?.name ?? null}
        status={effectiveStatus}
        startedAt={activeTask?.started_at ?? null}
        endedAt={activeTask?.ended_at ?? null}
        inputTokens={taskState.inputTokens || activeTask?.input_tokens || 0}
        outputTokens={taskState.outputTokens || activeTask?.output_tokens || 0}
        costUsd={taskState.costUsd || activeTask?.cost_usd || 0}
        connectionState={connectionState}
        onStop={() => {
          if (activeTaskId) void cancelTask(activeTaskId);
        }}
      />

      <div className="min-h-0 flex-1">
        <Group
          orientation="horizontal"
          defaultLayout={defaultLayout}
          onLayoutChanged={onLayoutChanged}
        >
          <Panel id="timeline" defaultSize={52} minSize={30}>
            <ErrorBoundary panelName="Agent Timeline">
              <div className="flex h-full flex-col overflow-hidden">
                {taskState.pendingApproval && activeTaskId && (
                  <ApprovalBanner
                    approval={taskState.pendingApproval}
                    onDecide={async (decision, reason) => {
                      await decideApproval(
                        activeTaskId,
                        taskState.pendingApproval!.approvalId,
                        decision,
                        reason,
                      );
                    }}
                  />
                )}
                {taskState.pendingClarification && activeTaskId && (
                  <ClarificationCard
                    clarification={taskState.pendingClarification}
                    onAnswer={async (answer) => {
                      await apiClient.answerClarification(
                        activeTaskId,
                        taskState.pendingClarification!.id,
                        answer,
                      );
                    }}
                  />
                )}
                <div className="min-h-0 flex-1">
                  <AgentTimeline
                    taskState={taskState}
                    models={models}
                    selectedModel={selectedModel}
                    onSelectModel={setSelectedModel}
                    isProjectRunning={isTaskRunning}
                    disabled={!activeProjectId}
                    onStartTask={async (goal, budgets) => {
                      if (!activeProjectId) return;
                      await startTask(activeProjectId, goal, budgets);
                    }}
                    onRerunWithIntent={async (goal, forcedIntent) => {
                      if (!activeProjectId) return;
                      const created = await apiClient.createTask(activeProjectId, {
                        goal,
                        model: selectedModel,
                        orchestrated: true,
                        forced_intent: forcedIntent,
                      });
                      await fetchTasks(activeProjectId);
                      useAppStore.getState().selectTask(activeProjectId, created.id);
                    }}
                    onQueueNote={
                      activeTaskId
                        ? async (content) => {
                            await apiClient.queueUserNote(activeTaskId, content);
                          }
                        : undefined
                    }
                    onRollback={
                      activeTaskId
                        ? async (toStep) => {
                            await rollbackTask(activeTaskId, toStep);
                            setFilesRefreshToken((n) => n + 1);
                          }
                        : undefined
                    }
                  />
                </div>
              </div>
            </ErrorBoundary>
          </Panel>

          <Separator className="w-1.5 bg-slate-200 transition-colors hover:bg-indigo-400 dark:bg-slate-800 dark:hover:bg-indigo-600" />

          <Panel id="workspace" defaultSize={48} minSize={25}>
            <ErrorBoundary panelName="Workspace">
              <div className="flex h-full flex-col overflow-hidden">
                <div
                  role="tablist"
                  aria-label="Workspace tabs"
                  className="flex shrink-0 items-center gap-1 border-b border-slate-200 bg-slate-50/70 px-2 py-1 dark:border-slate-800 dark:bg-slate-900/70"
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "files"}
                    onClick={() => setRightTab("files")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "files"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Files
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "plan"}
                    onClick={() => setRightTab("plan")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "plan"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <ListChecks className="h-3.5 w-3.5" aria-hidden="true" />
                    Plan
                    {taskState.planSteps.length > 0 && (
                      <span className="rounded-full bg-slate-200 px-1.5 text-[10px] dark:bg-slate-700">
                        {taskState.planSteps.filter((s) => s.status === "done").length}/
                        {taskState.planSteps.length}
                      </span>
                    )}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "terminal"}
                    onClick={() => setRightTab("terminal")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "terminal"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <Terminal className="h-3.5 w-3.5" aria-hidden="true" />
                    Terminal
                    {taskState.terminalEntries.length > 0 && (
                      <span className="rounded-full bg-slate-200 px-1.5 text-[10px] dark:bg-slate-700">
                        {taskState.terminalEntries.length}
                      </span>
                    )}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "changes"}
                    onClick={() => setRightTab("changes")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "changes"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <FileDiff className="h-3.5 w-3.5" aria-hidden="true" />
                    Changes
                    {taskState.fileChanges.length > 0 && (
                      <span className="rounded-full bg-slate-200 px-1.5 text-[10px] dark:bg-slate-700">
                        {taskState.fileChanges.length}
                      </span>
                    )}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "sources"}
                    onClick={() => setRightTab("sources")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "sources"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    Sources
                    {taskState.sourcesCount > 0 && (
                      <span className="rounded-full bg-slate-200 px-1.5 text-[10px] dark:bg-slate-700">
                        {taskState.sourcesCount}
                      </span>
                    )}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "verify"}
                    onClick={() => setRightTab("verify")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "verify"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    Verify
                    {taskState.verifications.length > 0 && (
                      <span className="rounded-full bg-slate-200 px-1.5 text-[10px] dark:bg-slate-700">
                        {taskState.verifications.length}
                      </span>
                    )}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "processes"}
                    onClick={() => setRightTab("processes")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "processes"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <Activity className="h-3.5 w-3.5" aria-hidden="true" />
                    Processes
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "search"}
                    onClick={() => setRightTab("search")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "search"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <Search className="h-3.5 w-3.5" aria-hidden="true" />
                    Search
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "repomap"}
                    onClick={() => setRightTab("repomap")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "repomap"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <MapIcon className="h-3.5 w-3.5" aria-hidden="true" />
                    Map
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "memory"}
                    onClick={() => setRightTab("memory")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "memory"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <Brain className="h-3.5 w-3.5" aria-hidden="true" />
                    Memory
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rightTab === "browser"}
                    onClick={() => setRightTab("browser")}
                    className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                      rightTab === "browser"
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-slate-100"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                    Browser
                  </button>
                  <div className="ml-auto">
                    <ContextMeterAndInspector
                      taskId={activeTaskId}
                      contextStats={taskState.contextStats}
                    />
                  </div>
                </div>

                <div className="relative min-h-0 flex-1">
                  {rightTab === "files" && (
                    <FileTreeEditor
                      projectId={activeProjectId}
                      isTaskRunning={isTaskRunning}
                      recentlyChangedFiles={taskState.recentlyChangedFiles}
                      refreshToken={filesRefreshToken}
                      theme={theme}
                    />
                  )}
                  {rightTab === "plan" && (
                    <PlanPanel
                      taskId={activeTaskId}
                      steps={taskState.planSteps}
                      planVersion={taskState.planVersion}
                      planHistory={taskState.planHistory}
                      awaitingApproval={taskState.awaitingPlanApproval}
                      activeStepId={taskState.activePlanStepId}
                    />
                  )}
                  {rightTab === "terminal" && (
                    <TerminalPanel entries={taskState.terminalEntries} />
                  )}
                  {rightTab === "changes" && <ChangesPanel changes={taskState.fileChanges} />}
                  {rightTab === "sources" && (
                    <SourcesPanel taskId={activeTaskId} sourcesCount={taskState.sourcesCount} />
                  )}
                  {rightTab === "verify" && (
                    <VerificationPanel
                      projectId={activeProjectId}
                      taskId={activeTaskId}
                      liveVerifications={taskState.verifications}
                      debugAttempts={taskState.debugAttempts}
                    />
                  )}
                  {rightTab === "processes" && (
                    <ProcessesPanel taskId={activeTaskId} processes={taskState.processes} />
                  )}
                  {rightTab === "search" && <CodeSearchPanel projectId={activeProjectId} />}
                  {rightTab === "repomap" && <RepoMapPanel projectId={activeProjectId} />}
                  {rightTab === "memory" && <MemoryPanel projectId={activeProjectId} />}
                  {rightTab === "browser" && (
                    <BrowserPanel taskId={activeTaskId} browser={taskState.browser} />
                  )}
                </div>
              </div>
            </ErrorBoundary>
          </Panel>
        </Group>
      </div>
    </div>
  );
}
