import { useState } from "react";
import { Rocket } from "lucide-react";

interface DeployPanelProps {
  projectId: string;
  onDeploy?: (provider: string, target: "preview" | "production") => Promise<{ url: string; status: string }>;
}

export function DeployPanel({ projectId, onDeploy }: DeployPanelProps) {
  const [provider, setProvider] = useState("fake");
  const [target, setTarget] = useState<"preview" | "production">("preview");
  const [result, setResult] = useState<{ url: string; status: string } | null>(null);

  async function handleDeploy() {
    if (onDeploy) {
      setResult(await onDeploy(provider, target));
      return;
    }
    const res = await fetch(`/api/projects/${projectId}/deployments`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, target }),
    });
    if (res.ok) {
      setResult((await res.json()) as { url: string; status: string });
    }
  }

  return (
    <section aria-label="Deployment panel" className="space-y-3 p-3 text-xs">
      <div className="flex items-center gap-2 font-semibold">
        <Rocket className="h-4 w-4 text-emerald-600" aria-hidden="true" />
        <span>Deployments</span>
      </div>
      <div className="flex gap-2">
        <label className="sr-only" htmlFor="deploy-provider">
          Deploy provider
        </label>
        <select
          id="deploy-provider"
          value={provider}
          onChange={(e) => setProvider(e.target.value)}
          className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-950"
        >
          <option value="fake">Preview Sandbox</option>
          <option value="static_bundle">Static Bundle</option>
          <option value="netlify">Netlify</option>
          <option value="vercel">Vercel</option>
        </select>
        <label className="sr-only" htmlFor="deploy-target">
          Deploy target
        </label>
        <select
          id="deploy-target"
          value={target}
          onChange={(e) => setTarget(e.target.value as "preview" | "production")}
          className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-950"
        >
          <option value="preview">Preview</option>
          <option value="production">Production</option>
        </select>
        <button
          type="button"
          onClick={() => void handleDeploy()}
          className="rounded bg-emerald-600 px-3 py-1 font-medium text-white hover:bg-emerald-700"
        >
          Deploy
        </button>
      </div>
      {result && (
        <div role="status" className="rounded bg-emerald-50 p-2 text-emerald-900">
          Status: {result.status} — {result.url}
        </div>
      )}
    </section>
  );
}
