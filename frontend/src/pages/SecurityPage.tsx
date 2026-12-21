import { useEffect, useState } from "react";
import { KeyRound, ShieldCheck, Trash2 } from "lucide-react";

interface SessionItem {
  id: string;
  ip_address: string | null;
  user_agent: string | null;
  created_at: string;
  last_seen_at: string;
  current: boolean;
}

interface TokenItem {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  revoked: boolean;
}

export function SecurityPage() {
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [tokens, setTokens] = useState<TokenItem[]>([]);
  const [tokenName, setTokenName] = useState("");
  const [newToken, setNewToken] = useState<string | null>(null);
  const [mfaUri, setMfaUri] = useState<string | null>(null);

  async function refresh() {
    const [sRes, tRes] = await Promise.all([
      fetch("/api/auth/sessions").catch(() => null),
      fetch("/api/tokens").catch(() => null),
    ]);
    if (sRes?.ok) setSessions((await sRes.json()) as SessionItem[]);
    if (tRes?.ok) setTokens((await tRes.json()) as TokenItem[]);
  }

  useEffect(() => {
    void refresh();
  }, []);

  async function createToken(e: React.FormEvent) {
    e.preventDefault();
    if (!tokenName.trim()) return;
    const res = await fetch("/api/tokens", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: tokenName.trim(), scopes: ["read", "write"] }),
    });
    if (res.ok) {
      const data = (await res.json()) as { token: string };
      setNewToken(data.token);
      setTokenName("");
      await refresh();
    }
  }

  async function enableMfa() {
    const res = await fetch("/api/auth/mfa/setup", { method: "POST" });
    if (res.ok) {
      const data = (await res.json()) as { otpauth_uri: string };
      setMfaUri(data.otpauth_uri);
    }
  }

  return (
    <main className="mx-auto max-w-4xl space-y-6 overflow-y-auto p-6">
      <div className="flex items-center gap-2">
        <ShieldCheck className="h-5 w-5 text-blue-600" aria-hidden="true" />
        <h1 className="text-xl font-semibold">Security, Sessions &amp; API Tokens</h1>
      </div>

      <section className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
        <h2 className="mb-2 text-sm font-semibold">Two-Factor Authentication (TOTP)</h2>
        <button
          type="button"
          onClick={() => void enableMfa()}
          className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white dark:bg-slate-100 dark:text-slate-900"
        >
          Generate TOTP Secret
        </button>
        {mfaUri && (
          <p className="mt-2 break-all rounded bg-slate-100 p-2 font-mono text-xs dark:bg-slate-900">
            {mfaUri}
          </p>
        )}
      </section>

      <section className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold">Active Sessions</h2>
          <button
            type="button"
            onClick={async () => {
              await fetch("/api/auth/logout-all", { method: "POST" });
              await refresh();
            }}
            className="rounded border border-red-300 px-2.5 py-1 text-xs text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-300"
          >
            Log out everywhere
          </button>
        </div>
        <ul className="space-y-2 text-xs">
          {sessions.length === 0 && <li className="text-slate-500">No active sessions.</li>}
          {sessions.map((s) => (
            <li
              key={s.id}
              className="flex items-center justify-between rounded border border-slate-100 p-2 dark:border-slate-800"
            >
              <div>
                <span className="font-medium">{s.ip_address ?? "local"}</span>
                {s.current && (
                  <span className="ml-2 rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] text-emerald-800">
                    Current
                  </span>
                )}
                <div className="text-slate-500">{s.user_agent ?? "Unknown client"}</div>
              </div>
              <button
                type="button"
                aria-label={`Revoke session ${s.id}`}
                onClick={async () => {
                  await fetch(`/api/auth/sessions/${s.id}`, { method: "DELETE" });
                  await refresh();
                }}
                className="rounded p-1 text-slate-500 hover:text-red-600"
              >
                <Trash2 className="h-4 w-4" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
        <div className="mb-3 flex items-center gap-2">
          <KeyRound className="h-4 w-4" aria-hidden="true" />
          <h2 className="text-sm font-semibold">API Tokens</h2>
        </div>
        <form onSubmit={createToken} className="mb-3 flex gap-2">
          <input
            type="text"
            aria-label="New API token name"
            placeholder="Token name (e.g. CI runner)"
            value={tokenName}
            onChange={(e) => setTokenName(e.target.value)}
            className="flex-1 rounded border border-slate-300 px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950"
          />
          <button
            type="submit"
            className="rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            Create Token
          </button>
        </form>
        {newToken && (
          <div role="status" className="mb-3 rounded bg-amber-50 p-2 text-xs text-amber-900 dark:bg-amber-950 dark:text-amber-100">
            Copy now (shown once): <code className="font-mono">{newToken}</code>
          </div>
        )}
        <ul className="space-y-1.5 text-xs">
          {tokens.map((t) => (
            <li
              key={t.id}
              className="flex items-center justify-between rounded border border-slate-100 p-2 dark:border-slate-800"
            >
              <span>
                <strong>{t.name}</strong> ({t.prefix}…) [{t.scopes.join(", ")}]
                {t.revoked && " — Revoked"}
              </span>
              {!t.revoked && (
                <button
                  type="button"
                  onClick={async () => {
                    await fetch(`/api/tokens/${t.id}`, { method: "DELETE" });
                    await refresh();
                  }}
                  className="text-red-600 hover:underline"
                >
                  Revoke
                </button>
              )}
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
