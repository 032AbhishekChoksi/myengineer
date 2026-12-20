import { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import type { UsageSummary } from "../api/types";

export function UsagePage() {
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    void apiClient
      .getUsage()
      .then(setSummary)
      .finally(() => setLoading(false));
  }, []);

  return (
    <main className="flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-4xl space-y-6">
        <div>
          <h1 className="text-xl font-semibold">LLM Usage & Cost</h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Aggregated token consumption and estimated USD cost across all projects.
          </p>
        </div>

        {loading || !summary ? (
          <p className="text-sm text-slate-500">Loading usage...</p>
        ) : (
          <>
            <div className="grid gap-4 sm:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-900">
                <div className="text-xs text-slate-500">Total Calls</div>
                <div className="mt-1 text-2xl font-semibold">{summary.total_calls}</div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-900">
                <div className="text-xs text-slate-500">Input Tokens</div>
                <div className="mt-1 text-2xl font-semibold">
                  {summary.total_input_tokens.toLocaleString()}
                </div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-900">
                <div className="text-xs text-slate-500">Output Tokens</div>
                <div className="mt-1 text-2xl font-semibold">
                  {summary.total_output_tokens.toLocaleString()}
                </div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-900">
                <div className="text-xs text-slate-500">Total Cost</div>
                <div className="mt-1 text-2xl font-semibold">
                  ${summary.total_cost_usd.toFixed(4)}
                </div>
              </div>
            </div>

            <div className="overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800">
              <table className="w-full text-left text-sm">
                <thead className="bg-slate-50 text-xs uppercase text-slate-500 dark:bg-slate-900">
                  <tr>
                    <th className="px-4 py-3">Date</th>
                    <th className="px-4 py-3">Provider</th>
                    <th className="px-4 py-3">Model</th>
                    <th className="px-4 py-3 text-right">Calls</th>
                    <th className="px-4 py-3 text-right">Input</th>
                    <th className="px-4 py-3 text-right">Output</th>
                    <th className="px-4 py-3 text-right">Cost (USD)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {summary.breakdown.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="px-4 py-6 text-center text-slate-500">
                        No LLM calls recorded yet.
                      </td>
                    </tr>
                  ) : (
                    summary.breakdown.map((row) => (
                      <tr key={`${row.date}-${row.provider}-${row.model}`}>
                        <td className="px-4 py-2.5">{row.date}</td>
                        <td className="px-4 py-2.5">{row.provider}</td>
                        <td className="px-4 py-2.5 font-mono text-xs">{row.model}</td>
                        <td className="px-4 py-2.5 text-right">{row.calls}</td>
                        <td className="px-4 py-2.5 text-right">
                          {row.input_tokens.toLocaleString()}
                        </td>
                        <td className="px-4 py-2.5 text-right">
                          {row.output_tokens.toLocaleString()}
                        </td>
                        <td className="px-4 py-2.5 text-right">${row.cost_usd.toFixed(6)}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </main>
  );
}
