import { useEffect, useState } from "react";
import { BarChart3 } from "lucide-react";

interface EvalRunSummary {
  run_id: string;
  suite: string;
  split: string;
  n: number;
  resolved: number;
  resolved_rate: number;
  ci_95: [number, number];
  total_cost_usd: number;
}

export function EvalsPage() {
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);

  useEffect(() => {
    void (async () => {
      const res = await fetch("/api/admin/evals/runs").catch(() => null);
      if (res?.ok) setRuns((await res.json()) as EvalRunSummary[]);
    })();
  }, []);

  return (
    <main className="mx-auto max-w-5xl space-y-6 overflow-y-auto p-6">
      <div className="flex items-center gap-2">
        <BarChart3 className="h-5 w-5 text-blue-600" aria-hidden="true" />
        <h1 className="text-xl font-semibold">Evaluation Dashboard (Admin)</h1>
      </div>

      <section className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="border-b border-slate-200 dark:border-slate-800">
              <th className="py-1.5 pr-3">Run ID</th>
              <th className="py-1.5 pr-3">Suite</th>
              <th className="py-1.5 pr-3">Split</th>
              <th className="py-1.5 pr-3">Resolved</th>
              <th className="py-1.5 pr-3">95% Wilson CI</th>
              <th className="py-1.5">Cost</th>
            </tr>
          </thead>
          <tbody>
            {runs.length === 0 && (
              <tr>
                <td colSpan={6} className="py-4 text-slate-500">
                  No evaluation runs recorded.
                </td>
              </tr>
            )}
            {runs.map((r) => (
              <tr key={r.run_id} className="border-b border-slate-100 dark:border-slate-900">
                <td className="py-1.5 pr-3 font-mono">{r.run_id}</td>
                <td className="py-1.5 pr-3">{r.suite}</td>
                <td className="py-1.5 pr-3">{r.split}</td>
                <td className="py-1.5 pr-3">
                  {r.resolved}/{r.n} ({(r.resolved_rate * 100).toFixed(1)}%)
                </td>
                <td className="py-1.5 pr-3">
                  [{(r.ci_95[0] * 100).toFixed(1)}%, {(r.ci_95[1] * 100).toFixed(1)}%]
                </td>
                <td className="py-1.5">${r.total_cost_usd.toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </main>
  );
}
