import { CheckCircle2, KeyRound, Loader2, Trash2, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import type { ModelInfo, ModelRolesPayload, ProviderStatus } from "../api/types";
import { useAppStore } from "../store/useAppStore";

export function SettingsPage() {
  const { fetchModels } = useAppStore();
  const [providers, setProviders] = useState<ProviderStatus[]>([]);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [roles, setRoles] = useState<ModelRolesPayload["roles"]>({});
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({});
  const [urlDrafts, setUrlDrafts] = useState<Record<string, string>>({});
  const [testResults, setTestResults] = useState<
    Record<string, { ok: boolean; error: string | null }>
  >({});
  const [testing, setTesting] = useState<Record<string, boolean>>({});
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [searchProvider, setSearchProvider] = useState("duckduckgo");
  const [googleApiKey, setGoogleApiKey] = useState("");
  const [googleCseId, setGoogleCseId] = useState("");
  const [googleConfigured, setGoogleConfigured] = useState(false);
  const [browserEnabled, setBrowserEnabled] = useState(false);
  const [respectRobots, setRespectRobots] = useState(true);
  const [maxSearches, setMaxSearches] = useState("8");
  const [searchTestResult, setSearchTestResult] = useState<{
    ok: boolean;
    error: string | null;
  } | null>(null);

  async function loadAll() {
    const [provList, modelList, rolePayload] = await Promise.all([
      apiClient.listProviders(),
      apiClient.listModels(),
      apiClient.getModelRoles(),
    ]);
    setProviders(provList);
    setModels(modelList);
    setRoles(rolePayload.roles);
    const urls: Record<string, string> = {};
    for (const p of provList) {
      urls[p.provider] = p.base_url ?? "";
    }
    setUrlDrafts(urls);
  }

  useEffect(() => {
    void loadAll();
    void fetch("/api/settings/search")
      .then((r) => (r.ok ? r.json() : null))
      .then((d: Record<string, unknown> | null) => {
        if (!d) return;
        if (typeof d.provider === "string") setSearchProvider(d.provider);
        if (typeof d.google_cse_id === "string") setGoogleCseId(d.google_cse_id);
        if (typeof d.google_configured === "boolean") setGoogleConfigured(d.google_configured);
        if (typeof d.browser_enabled === "boolean") setBrowserEnabled(d.browser_enabled);
        if (typeof d.respect_robots === "boolean") setRespectRobots(d.respect_robots);
        if (typeof d.max_searches === "number") setMaxSearches(String(d.max_searches));
      })
      .catch(() => {});
  }, []);

  async function handleSaveProvider(provider: string) {
    const apiKey = keyDrafts[provider]?.trim() || undefined;
    const baseUrl = urlDrafts[provider]?.trim() || null;
    const updated = await apiClient.updateProvider(provider, {
      api_key: apiKey,
      base_url: baseUrl,
    });
    setProviders((prev) => prev.map((p) => (p.provider === provider ? updated : p)));
    setKeyDrafts((prev) => ({ ...prev, [provider]: "" }));
    setStatusMsg(`Saved settings for ${provider}.`);
    await fetchModels();
  }

  async function handleDeleteProvider(provider: string) {
    await apiClient.deleteProvider(provider);
    await loadAll();
    await fetchModels();
    setStatusMsg(`Cleared stored credentials for ${provider}.`);
  }

  async function handleTestProvider(provider: string) {
    setTesting((prev) => ({ ...prev, [provider]: true }));
    try {
      const res = await apiClient.testProvider(provider);
      setTestResults((prev) => ({ ...prev, [provider]: { ok: res.ok, error: res.error } }));
    } finally {
      setTesting((prev) => ({ ...prev, [provider]: false }));
    }
  }

  async function handleRoleChange(roleName: string, defaultModel: string) {
    const updatedRoles = {
      ...roles,
      [roleName]: {
        default: defaultModel,
        fallbacks: roles[roleName]?.fallbacks ?? [],
      },
    };
    const saved = await apiClient.updateModelRoles({ roles: updatedRoles });
    setRoles(saved.roles);
    setStatusMsg(`Updated default model for role '${roleName}'.`);
  }

  return (
    <main className="flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-4xl space-y-8">
        <div>
          <h1 className="text-xl font-semibold">Settings</h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Configure LLM provider API keys (stored Fernet-encrypted) and default model roles.
          </p>
        </div>

        {statusMsg && (
          <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-2 text-sm text-indigo-800 dark:border-indigo-900/60 dark:bg-indigo-950/60 dark:text-indigo-200">
            {statusMsg}
          </div>
        )}

        <section aria-labelledby="roles-heading" className="space-y-4">
          <h2 id="roles-heading" className="text-base font-semibold">
            Model Roles
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {Object.entries(roles).map(([roleName, cfg]) => (
              <div
                key={roleName}
                className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-900"
              >
                <label
                  htmlFor={`role-${roleName}`}
                  className="block text-sm font-medium capitalize"
                >
                  {roleName}
                </label>
                <select
                  id={`role-${roleName}`}
                  value={cfg.default ?? ""}
                  onChange={(e) => void handleRoleChange(roleName, e.target.value)}
                  className="mt-2 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-700 dark:bg-slate-950"
                >
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name} ({m.provider})
                    </option>
                  ))}
                </select>
              </div>
            ))}
          </div>
        </section>

        <section aria-labelledby="providers-heading" className="space-y-4">
          <h2 id="providers-heading" className="text-base font-semibold">
            Providers
          </h2>
          <div className="grid gap-4 md:grid-cols-2">
            {providers.map((p) => {
              const test = testResults[p.provider];
              return (
                <div
                  key={p.provider}
                  className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <KeyRound className="h-4 w-4 text-indigo-500" />
                      <h3 className="font-medium">{p.display_name}</h3>
                    </div>
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                        p.configured
                          ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                          : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                      }`}
                    >
                      {p.configured ? `Configured (${p.source})` : "Not configured"}
                    </span>
                  </div>

                  {p.masked_key && (
                    <p className="mt-1 text-xs text-slate-500">Key: {p.masked_key}</p>
                  )}

                  <div className="mt-3 space-y-2.5">
                    {p.requires_api_key && (
                      <div>
                        <label
                          htmlFor={`key-${p.provider}`}
                          className="block text-xs font-medium text-slate-600 dark:text-slate-400"
                        >
                          API Key (write-only)
                        </label>
                        <input
                          id={`key-${p.provider}`}
                          type="password"
                          value={keyDrafts[p.provider] ?? ""}
                          onChange={(e) =>
                            setKeyDrafts((prev) => ({ ...prev, [p.provider]: e.target.value }))
                          }
                          placeholder="Enter new API key..."
                          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-700 dark:bg-slate-950"
                        />
                      </div>
                    )}
                    <div>
                      <label
                        htmlFor={`url-${p.provider}`}
                        className="block text-xs font-medium text-slate-600 dark:text-slate-400"
                      >
                        Base URL (optional)
                      </label>
                      <input
                        id={`url-${p.provider}`}
                        type="url"
                        value={urlDrafts[p.provider] ?? ""}
                        onChange={(e) =>
                          setUrlDrafts((prev) => ({ ...prev, [p.provider]: e.target.value }))
                        }
                        placeholder="https://..."
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-700 dark:bg-slate-950"
                      />
                    </div>
                  </div>

                  <div className="mt-4 flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void handleSaveProvider(p.provider)}
                      className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    >
                      Save
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleTestProvider(p.provider)}
                      disabled={testing[p.provider]}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      {testing[p.provider] && <Loader2 className="h-3 w-3 animate-spin" />}
                      Test connection
                    </button>
                    {p.source === "db" && (
                      <button
                        type="button"
                        onClick={() => void handleDeleteProvider(p.provider)}
                        aria-label={`Delete ${p.provider} key`}
                        className="ml-auto rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/50 dark:hover:text-red-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>

                  {test && (
                    <div
                      className={`mt-2 flex items-center gap-1.5 text-xs ${
                        test.ok
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-red-600 dark:text-red-400"
                      }`}
                    >
                      {test.ok ? (
                        <>
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          <span>Connection OK</span>
                        </>
                      ) : (
                        <>
                          <XCircle className="h-3.5 w-3.5" />
                          <span>{test.error ?? "Connection failed"}</span>
                        </>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>

        <section aria-labelledby="search-heading" className="space-y-4">
          <h2 id="search-heading" className="text-base font-semibold">
            Web Research & Browser Settings
          </h2>
          <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex flex-wrap items-center gap-4 text-sm">
              <label className="flex items-center gap-2">
                <span>Search Provider:</span>
                <select
                  value={searchProvider}
                  onChange={(e) => setSearchProvider(e.target.value)}
                  className="rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-950"
                >
                  <option value="duckduckgo">DuckDuckGo Lite (Keyless)</option>
                  <option value="google">Google Custom Search</option>
                  <option value="searxng">SearXNG (Self-hosted)</option>
                  <option value="brave">Brave Search</option>
                  <option value="tavily">Tavily</option>
                </select>
              </label>
              <label className="flex items-center gap-2">
                <span>Max searches/task:</span>
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={maxSearches}
                  onChange={(e) => setMaxSearches(e.target.value)}
                  className="w-16 rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-700"
                />
              </label>
            </div>
            {searchProvider === "google" && (
              <div className="grid gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs dark:border-slate-800 dark:bg-slate-950/60 md:grid-cols-2">
                <div>
                  <div className="flex items-center justify-between">
                    <label htmlFor="google-api-key" className="font-medium text-slate-600 dark:text-slate-400">
                      Google API Key (write-only)
                    </label>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                        googleConfigured
                          ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                          : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                      }`}
                    >
                      {googleConfigured ? "Configured" : "Not configured"}
                    </span>
                  </div>
                  <input
                    id="google-api-key"
                    type="password"
                    value={googleApiKey}
                    onChange={(e) => setGoogleApiKey(e.target.value)}
                    placeholder={googleConfigured ? "Leave blank to keep existing key" : "AIza..."}
                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="google-cse-id" className="block font-medium text-slate-600 dark:text-slate-400">
                    Google Search Engine ID (CX)
                  </label>
                  <input
                    id="google-cse-id"
                    type="text"
                    value={googleCseId}
                    onChange={(e) => setGoogleCseId(e.target.value)}
                    placeholder="e.g. 017576662512468239146:omuauf_lfve"
                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
                  />
                </div>
              </div>
            )}
            <div className="flex flex-wrap items-center gap-6 text-sm">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={browserEnabled}
                  onChange={(e) => setBrowserEnabled(e.target.checked)}
                />
                <span>Enable isolated browser worker escalation</span>
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={respectRobots}
                  onChange={(e) => setRespectRobots(e.target.checked)}
                />
                <span>Respect robots.txt</span>
              </label>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  void fetch("/api/settings/search", {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                      provider: searchProvider,
                      google_api_key: googleApiKey.trim() || null,
                      google_cse_id: googleCseId.trim() || null,
                      browser_enabled: browserEnabled,
                      respect_robots: respectRobots,
                      max_searches: Number.parseInt(maxSearches, 10) || 8,
                    }),
                  })
                    .then((r) => (r.ok ? r.json() : null))
                    .then((saved: Record<string, unknown> | null) => {
                      if (saved && typeof saved.google_configured === "boolean") {
                        setGoogleConfigured(saved.google_configured);
                      }
                      setGoogleApiKey("");
                      setStatusMsg("Saved search & research settings.");
                    });
                }}
                className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
              >
                Save Research Settings
              </button>
              <button
                type="button"
                onClick={() => {
                  void fetch("/api/settings/search/test", { method: "POST" })
                    .then((r) => r.json())
                    .then((res: { ok: boolean; error: string | null }) => setSearchTestResult(res));
                }}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                Test Search
              </button>
              {searchTestResult && (
                <span className="text-xs">
                  {searchTestResult.ok ? "Search OK" : (searchTestResult.error ?? "Failed")}
                </span>
              )}
            </div>
          </div>
        </section>
      </div>
    </main>
  );
}
