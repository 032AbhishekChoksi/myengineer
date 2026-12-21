import { useState } from "react";
import { GitBranch, GitPullRequest, ShieldAlert } from "lucide-react";

interface GitPanelProps {
  projectId: string;
  onPublishCheck?: (branch: string) => Promise<{ ok: boolean; high_risk_paths?: string[] }>;
}

export function GitPanel({ projectId, onPublishCheck }: GitPanelProps) {
  const [branch, setBranch] = useState("myengineer/feature");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [highRisk, setHighRisk] = useState<string[]>([]);

  async function handlePublishCheck() {
    setStatusMsg(null);
    if (onPublishCheck) {
      const res = await onPublishCheck(branch);
      setHighRisk(res.high_risk_paths ?? []);
      setStatusMsg(res.ok ? "Pre-push checks passed. Ready for approval." : "Blocked");
      return;
    }
    const res = await fetch(`/api/projects/${projectId}/git/publish`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ branch_name: branch }),
    });
    if (res.ok) {
      const data = (await res.json()) as { high_risk_paths?: string[] };
      setHighRisk(data.high_risk_paths ?? []);
      setStatusMsg("Pre-push checks passed. Ready for approval.");
    } else {
      setStatusMsg("Pre-push checks blocked publish.");
    }
  }

  return (
    <section aria-label="Git workflow panel" className="space-y-3 p-3 text-xs">
      <div className="flex items-center gap-2 font-semibold">
        <GitBranch className="h-4 w-4 text-blue-600" aria-hidden="true" />
        <span>Git &amp; Pull Request</span>
      </div>
      <div>
        <label htmlFor="git-branch-input" className="block font-medium">
          Target Branch
        </label>
        <input
          id="git-branch-input"
          type="text"
          value={branch}
          onChange={(e) => setBranch(e.target.value)}
          className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-950"
        />
      </div>
      <button
        type="button"
        onClick={() => void handlePublishCheck()}
        className="inline-flex items-center gap-1.5 rounded bg-blue-600 px-3 py-1.5 font-medium text-white hover:bg-blue-700"
      >
        <GitPullRequest className="h-3.5 w-3.5" aria-hidden="true" />
        Run Pre-Push Check
      </button>
      {statusMsg && (
        <div role="status" className="rounded bg-slate-100 p-2 dark:bg-slate-900">
          {statusMsg}
        </div>
      )}
      {highRisk.length > 0 && (
        <div role="alert" className="flex items-start gap-2 rounded bg-amber-50 p-2 text-amber-900">
          <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>High-risk paths modified: {highRisk.join(", ")}</span>
        </div>
      )}
    </section>
  );
}
