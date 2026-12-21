import { useEffect, useState } from "react";
import { Activity, ShieldAlert } from "lucide-react";

interface ReadyStatus {
  status: string;
  database: string;
  app_mode: string;
  sandbox_runtime: string;
  key_provider: string;
  egress_proxy_configured: boolean;
}

interface AuditEntry {
  id: string;
  seq: number;
  action: string;
  resource_type: string;
  resource_id: string | null;
  outcome: string;
  created_at: string;
}

export function AdminPage() {
  const [ready, setReady] = useState<ReadyStatus | null>(null);
  const [audit, setAudit] = useState<AuditEntry[]>([]);

  useEffect(() => {
    void (async () => {
      const [rRes, aRes] = await Promise.all([
        fetch("/readyz").catch(() => null),
        fetch("/api/admin/audit").catch(() => null),
      ]);
      if (rRes?.ok) setReady((await rRes.json()) as ReadyStatus);
      if (aRes?.ok) setAudit((await aRes.json()) as AuditEntry[]);
    })();
  }, []);

  return (
    <main className="mx-auto max-w-5xl space-y-6 overflow-y-auto p-6">
      <div className="flex items-center gap-2">
        <ShieldAlert className="h-5 w-5 text-blue-600" aria-hidden="true" />
        <h1 className="text-xl font-semibold">Admin Console</h1>
      </div>

      <section className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
        <div className="mb-2 flex items-center gap-2">
          <Activity className="h-4 w-4 text-emerald-600" aria-hidden="true" />
          <h2 className="text-sm font-semibold">System Health &amp; Isolation</h2>
        </div>
        {ready ? (
          <dl className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
            <div>
              <dt className="text-slate-500">Mode</dt>
              <dd className="font-medium">{ready.app_mode}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Sandbox Runtime</dt>
              <dd className="font-medium">{ready.sandbox_runtime}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Key Provider</dt>
              <dd className="font-medium">{ready.key_provider}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Database</dt>
              <dd className="font-medium">{ready.database}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Egress Proxy</dt>
              <dd className="font-medium">{ready.egress_proxy_configured ? "Configured" : "Off"}</dd>
            </div>
          </dl>
        ) : (
          <p className="text-xs text-slate-500">Loading health status...</p>
        )}
      </section>

      <section className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
        <h2 className="mb-2 text-sm font-semibold">Audit Log</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800">
                <th className="py-1.5 pr-3">Seq</th>
                <th className="py-1.5 pr-3">Action</th>
                <th className="py-1.5 pr-3">Resource</th>
                <th className="py-1.5 pr-3">Outcome</th>
                <th className="py-1.5">Time</th>
              </tr>
            </thead>
            <tbody>
              {audit.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-3 text-slate-500">
                    No audit entries recorded yet.
                  </td>
                </tr>
              )}
              {audit.map((row) => (
                <tr key={row.id} className="border-b border-slate-100 dark:border-slate-900">
                  <td className="py-1.5 pr-3 font-mono">{row.seq}</td>
                  <td className="py-1.5 pr-3">{row.action}</td>
                  <td className="py-1.5 pr-3">
                    {row.resource_type}
                    {row.resource_id ? `:${row.resource_id.slice(0, 8)}` : ""}
                  </td>
                  <td className="py-1.5 pr-3">{row.outcome}</td>
                  <td className="py-1.5 text-slate-500">{row.created_at}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </main>
  );
}
