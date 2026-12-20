import { useCallback, useEffect, useState } from "react";
import { AlertCircle, FileCode2, Folder, FolderOpen, RefreshCw, Save } from "lucide-react";
import Editor from "@monaco-editor/react";
import { apiClient, ApiError } from "../api/client";
import type { FileTreeNode } from "../api/types";

interface FileTreeEditorProps {
  projectId: string | null;
  isTaskRunning: boolean;
  recentlyChangedFiles: Record<string, number>;
  refreshToken: number;
  theme: "light" | "dark";
}

function detectLanguage(path: string): string {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  const map: Record<string, string> = {
    py: "python",
    ts: "typescript",
    tsx: "typescript",
    js: "javascript",
    jsx: "javascript",
    json: "json",
    md: "markdown",
    yml: "yaml",
    yaml: "yaml",
    sh: "shell",
    css: "css",
    html: "html",
    sql: "sql",
  };
  return map[ext] ?? "plaintext";
}

function TreeBranch({
  nodes,
  depth,
  selectedPath,
  recentlyChangedFiles,
  onSelectFile,
}: {
  nodes: FileTreeNode[];
  depth: number;
  selectedPath: string | null;
  recentlyChangedFiles: Record<string, number>;
  onSelectFile: (path: string) => void;
}) {
  const [openDirs, setOpenDirs] = useState<Record<string, boolean>>({});

  return (
    <ul className="space-y-0.5" role={depth === 0 ? "tree" : "group"}>
      {nodes.map((node) => {
        const isOpen = openDirs[node.path] ?? depth < 1;
        const isChanged = Boolean(recentlyChangedFiles[node.path]);
        const isSelected = selectedPath === node.path;

        if (node.is_dir) {
          return (
            <li key={node.id} role="treeitem" aria-expanded={isOpen}>
              <button
                type="button"
                onClick={() => setOpenDirs((prev) => ({ ...prev, [node.path]: !isOpen }))}
                style={{ paddingLeft: `${depth * 12 + 8}px` }}
                className="flex w-full items-center gap-1.5 rounded px-2 py-1 text-left text-xs text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                {isOpen ? (
                  <FolderOpen className="h-3.5 w-3.5 shrink-0 text-amber-500" aria-hidden="true" />
                ) : (
                  <Folder className="h-3.5 w-3.5 shrink-0 text-amber-500" aria-hidden="true" />
                )}
                <span className="truncate">{node.name}</span>
              </button>
              {isOpen && node.children && node.children.length > 0 && (
                <TreeBranch
                  nodes={node.children}
                  depth={depth + 1}
                  selectedPath={selectedPath}
                  recentlyChangedFiles={recentlyChangedFiles}
                  onSelectFile={onSelectFile}
                />
              )}
            </li>
          );
        }

        return (
          <li key={node.id} role="treeitem" aria-selected={isSelected}>
            <button
              type="button"
              onClick={() => onSelectFile(node.path)}
              style={{ paddingLeft: `${depth * 12 + 8}px` }}
              className={`flex w-full items-center justify-between gap-1.5 rounded px-2 py-1 text-left text-xs ${
                isSelected
                  ? "bg-blue-100 font-medium text-blue-900 dark:bg-blue-950 dark:text-blue-100"
                  : "text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              <span className="flex min-w-0 items-center gap-1.5">
                <FileCode2 className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
                <span className="truncate">{node.name}</span>
              </span>
              {isChanged && (
                <span
                  title="Recently modified by agent"
                  className="h-2 w-2 shrink-0 rounded-full bg-emerald-500"
                />
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export function FileTreeEditor({
  projectId,
  isTaskRunning,
  recentlyChangedFiles,
  refreshToken,
  theme,
}: FileTreeEditorProps) {
  const [tree, setTree] = useState<FileTreeNode[]>([]);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [savedContent, setSavedContent] = useState("");
  const [etag, setEtag] = useState<string | null>(null);
  const [agentModifiedBanner, setAgentModifiedBanner] = useState(false);
  const [conflictOpen, setConflictOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadTree = useCallback(async () => {
    if (!projectId) {
      setTree([]);
      return;
    }
    try {
      const nodes = await apiClient.getProjectFiles(projectId);
      setTree(nodes);
    } catch {
      // Ignore transient load error
    }
  }, [projectId]);

  useEffect(() => {
    void loadTree();
  }, [loadTree, refreshToken]);

  const openFile = useCallback(
    async (path: string) => {
      if (!projectId) return;
      setErrorMsg(null);
      setAgentModifiedBanner(false);
      try {
        const res = await apiClient.getFileContent(projectId, path);
        setSelectedPath(res.path);
        setContent(res.content);
        setSavedContent(res.content);
        setEtag(res.etag);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Failed to load file");
      }
    },
    [projectId],
  );

  useEffect(() => {
    if (selectedPath && recentlyChangedFiles[selectedPath]) {
      setAgentModifiedBanner(true);
    }
  }, [selectedPath, recentlyChangedFiles]);

  const handleSave = async () => {
    if (!projectId || !selectedPath || !etag || isTaskRunning) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      const updated = await apiClient.putFileContent(projectId, selectedPath, content, etag);
      setEtag(updated.etag);
      setSavedContent(updated.content);
      setAgentModifiedBanner(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictOpen(true);
      } else {
        setErrorMsg(err instanceof Error ? err.message : "Save failed");
      }
    } finally {
      setSaving(false);
    }
  };

  const isDirty = content !== savedContent;

  return (
    <div className="flex h-full min-h-0">
      {/* File Tree */}
      <div className="w-52 shrink-0 overflow-y-auto border-r border-slate-200 p-2 dark:border-slate-800">
        <div className="mb-2 flex items-center justify-between px-1">
          <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Files
          </span>
          <button
            type="button"
            onClick={() => void loadTree()}
            title="Refresh file tree"
            className="rounded p-1 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
        {tree.length === 0 ? (
          <p className="px-2 py-4 text-xs text-slate-500">Workspace is empty.</p>
        ) : (
          <TreeBranch
            nodes={tree}
            depth={0}
            selectedPath={selectedPath}
            recentlyChangedFiles={recentlyChangedFiles}
            onSelectFile={(p) => void openFile(p)}
          />
        )}
      </div>

      {/* Editor */}
      <div className="flex min-w-0 flex-1 flex-col">
        {selectedPath ? (
          <>
            <div className="flex items-center justify-between border-b border-slate-200 px-3 py-1.5 text-xs dark:border-slate-800">
              <div className="flex items-center gap-2 truncate font-mono">
                <span className="truncate">{selectedPath}</span>
                {isDirty && <span className="text-amber-500">● modified</span>}
                {isTaskRunning && (
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500 dark:bg-slate-800">
                    Read-only while agent runs
                  </span>
                )}
              </div>
              <button
                type="button"
                disabled={!isDirty || isTaskRunning || saving}
                onClick={() => void handleSave()}
                className="inline-flex items-center gap-1 rounded bg-blue-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-40"
              >
                <Save className="h-3 w-3" aria-hidden="true" />
                {saving ? "Saving..." : "Save"}
              </button>
            </div>

            {agentModifiedBanner && (
              <div className="flex items-center justify-between border-b border-amber-200 bg-amber-50 px-3 py-1.5 text-xs text-amber-800 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-200">
                <span>Agent modified this file.</span>
                <button
                  type="button"
                  onClick={() => void openFile(selectedPath)}
                  className="rounded bg-amber-200 px-2 py-0.5 font-medium text-amber-900 hover:bg-amber-300 dark:bg-amber-900 dark:text-amber-100"
                >
                  Reload
                </button>
              </div>
            )}

            {errorMsg && (
              <div
                role="alert"
                className="flex items-center gap-2 border-b border-red-200 bg-red-50 px-3 py-1.5 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200"
              >
                <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{errorMsg}</span>
              </div>
            )}

            <div className="min-h-0 flex-1">
              <Editor
                height="100%"
                language={detectLanguage(selectedPath)}
                value={content}
                theme={theme === "dark" ? "vs-dark" : "light"}
                onChange={(val) => setContent(val ?? "")}
                options={{
                  readOnly: isTaskRunning,
                  minimap: { enabled: false },
                  fontSize: 13,
                  scrollBeyondLastLine: false,
                }}
              />
            </div>
          </>
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-slate-500">
            Select a file from the tree to view or edit.
          </div>
        )}
      </div>

      {/* 409 Conflict Resolution Dialog */}
      {conflictOpen && selectedPath && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="conflict-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
        >
          <div className="w-full max-w-md rounded-lg border border-slate-200 bg-white p-4 shadow-xl dark:border-slate-700 dark:bg-slate-900">
            <h3 id="conflict-title" className="text-sm font-semibold text-red-600 dark:text-red-400">
              File Conflict (409)
            </h3>
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
              <code>{selectedPath}</code> was modified on disk since you opened it. Reload the latest
              version from disk (discarding local edits) or cancel to copy your changes first.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setConflictOpen(false)}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs dark:border-slate-700"
              >
                Keep Editing
              </button>
              <button
                type="button"
                onClick={() => {
                  setConflictOpen(false);
                  void openFile(selectedPath);
                }}
                className="rounded bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
              >
                Reload from Disk
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
