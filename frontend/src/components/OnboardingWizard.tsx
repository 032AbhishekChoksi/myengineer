import { useState } from "react";
import { CheckCircle2, Rocket } from "lucide-react";

interface OnboardingWizardProps {
  onComplete: () => void;
}

export function OnboardingWizard({ onComplete }: OnboardingWizardProps) {
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [provider, setProvider] = useState("openai");
  const [apiKey, setApiKey] = useState("");
  const [projectName, setProjectName] = useState("hello-myengineer");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  async function saveProvider() {
    setStatusMsg(null);
    const res = await fetch(`/api/settings/providers/${provider}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: apiKey }),
    });
    if (res.ok) {
      setStep(2);
    } else {
      setStatusMsg("Failed to save provider credentials");
    }
  }

  async function createFirstProject() {
    setStatusMsg(null);
    const res = await fetch("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: projectName, description: "Onboarding sample project" }),
    });
    if (res.ok) {
      setStep(3);
    } else {
      setStatusMsg("Failed to create project");
    }
  }

  return (
    <section
      aria-label="Onboarding wizard"
      className="mx-auto my-8 max-w-lg rounded-lg border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="mb-4 flex items-center gap-2">
        <Rocket className="h-5 w-5 text-blue-600" aria-hidden="true" />
        <h2 className="text-base font-semibold">Welcome to MyEngineer (Step {step} of 3)</h2>
      </div>
      {statusMsg && (
        <div role="alert" className="mb-3 rounded bg-red-50 p-2 text-xs text-red-700">
          {statusMsg}
        </div>
      )}

      {step === 1 && (
        <div className="space-y-3">
          <p className="text-xs text-slate-600 dark:text-slate-400">
            1. Connect an LLM provider (or skip if using Ollama/local).
          </p>
          <label htmlFor="onboard-provider" className="block text-xs font-medium">
            Provider
          </label>
          <select
            id="onboard-provider"
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950"
          >
            <option value="openai">OpenAI</option>
            <option value="anthropic">Anthropic</option>
            <option value="gemini">Google Gemini</option>
            <option value="ollama">Ollama (Local)</option>
          </select>
          <label htmlFor="onboard-apikey" className="block text-xs font-medium">
            API Key
          </label>
          <input
            id="onboard-apikey"
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="sk-..."
            className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setStep(2)}
              className="rounded border border-slate-300 px-3 py-1.5 text-xs"
            >
              Skip
            </button>
            <button
              type="button"
              onClick={() => void saveProvider()}
              className="rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white"
            >
              Save &amp; Continue
            </button>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="space-y-3">
          <p className="text-xs text-slate-600 dark:text-slate-400">
            2. Create your first project workspace.
          </p>
          <label htmlFor="onboard-proj" className="block text-xs font-medium">
            Project Name
          </label>
          <input
            id="onboard-proj"
            type="text"
            value={projectName}
            onChange={(e) => setProjectName(e.target.value)}
            className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950"
          />
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => void createFirstProject()}
              className="rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white"
            >
              Create Project
            </button>
          </div>
        </div>
      )}

      {step === 3 && (
        <div className="space-y-3">
          <div className="flex items-center gap-2 text-emerald-700 dark:text-emerald-300">
            <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
            <span className="text-sm font-medium">You&apos;re ready to build!</span>
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-400">
            Try running a sample goal like &ldquo;Create a Python CLI with pytest tests&rdquo;.
          </p>
          <button
            type="button"
            onClick={onComplete}
            className="rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white"
          >
            Open Workspace
          </button>
        </div>
      )}
    </section>
  );
}
