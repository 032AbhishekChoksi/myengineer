import { RotateCcw, Send, Square } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";
import { useAppStore } from "../store/useAppStore";

export function ChatPanel() {
  const {
    projects,
    activeProjectId,
    messagesByProject,
    models,
    selectedModel,
    loadingMessages,
    streaming,
    streamingText,
    streamError,
    lastFailedPrompt,
    setSelectedModel,
    startChatStream,
    stopChatStream,
  } = useAppStore();
  const [draft, setDraft] = useState("");

  const activeProject = projects.find((p) => p.id === activeProjectId) ?? null;
  const messages = activeProject ? (messagesByProject[activeProject.id] ?? []) : [];

  async function submitMessage(textOverride?: string) {
    const text = (textOverride ?? draft).trim();
    if (!activeProject || !text || streaming) return;
    if (!textOverride) setDraft("");
    await startChatStream(activeProject.id, text);
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void submitMessage();
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitMessage();
    }
  }

  if (!activeProject) {
    return (
      <main className="flex flex-1 items-center justify-center p-8 text-center text-slate-500 dark:text-slate-400">
        <div>
          <h1 className="text-xl font-semibold text-slate-800 dark:text-slate-200">
            Welcome to MyEngineer
          </h1>
          <p className="mt-2 text-sm">
            Select an existing project or create a new one from the sidebar.
          </p>
        </div>
      </main>
    );
  }

  return (
    <main className="flex flex-1 flex-col overflow-hidden">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-6 py-3 dark:border-slate-800">
        <div>
          <h1 className="text-base font-semibold">{activeProject.name}</h1>
          {activeProject.description && (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {activeProject.description}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor="model-picker" className="text-xs font-medium text-slate-500">
            Model
          </label>
          <select
            id="model-picker"
            value={selectedModel}
            onChange={(e) => setSelectedModel(e.target.value)}
            disabled={streaming}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-700 dark:bg-slate-900"
          >
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.display_name} ({m.provider}){m.available ? "" : " [unconfigured]"}
              </option>
            ))}
          </select>
        </div>
      </header>

      {streamError && (
        <div
          role="alert"
          className="flex items-center justify-between border-b border-amber-200 bg-amber-50 px-6 py-2 text-xs text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/60 dark:text-amber-200"
        >
          <span>{streamError}</span>
          {lastFailedPrompt && (
            <button
              type="button"
              onClick={() => void submitMessage(lastFailedPrompt)}
              className="inline-flex items-center gap-1 rounded bg-amber-200/70 px-2.5 py-1 font-medium hover:bg-amber-200 dark:bg-amber-900/60 dark:hover:bg-amber-900"
            >
              <RotateCcw className="h-3 w-3" />
              Retry
            </button>
          )}
        </div>
      )}

      <section aria-label="Conversation messages" className="flex-1 space-y-4 overflow-y-auto p-6">
        {loadingMessages ? (
          <p className="text-sm text-slate-500">Loading messages...</p>
        ) : messages.length === 0 && !streaming ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">
            No messages yet. Send a message below to begin.
          </p>
        ) : (
          messages.map((msg) => (
            <article
              key={msg.id}
              className={`max-w-3xl rounded-xl px-4 py-3 text-sm ${
                msg.role === "user"
                  ? "ml-auto bg-indigo-600 text-white"
                  : "mr-auto border border-slate-200 bg-slate-50 text-slate-900 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-100"
              }`}
            >
              <div className="mb-1 flex items-center justify-between gap-4 text-xs opacity-75">
                <span className="font-medium">
                  {msg.role}
                  {msg.model ? ` · ${msg.model}` : ""}
                  {msg.is_partial ? " (partial)" : ""}
                </span>
              </div>
              <div className="whitespace-pre-wrap">{msg.content}</div>
              {(msg.input_tokens !== null || msg.output_tokens !== null) && (
                <div className="mt-2 border-t border-slate-200/60 pt-1.5 text-[11px] opacity-70 dark:border-slate-700/60">
                  {msg.input_tokens ?? 0} in / {msg.output_tokens ?? 0} out tokens
                  {msg.cost_usd !== null ? ` · $${msg.cost_usd.toFixed(6)}` : ""}
                </div>
              )}
            </article>
          ))
        )}

        {streaming && (
          <article className="mr-auto max-w-3xl rounded-xl border border-indigo-200 bg-slate-50 px-4 py-3 text-sm dark:border-indigo-900/60 dark:bg-slate-900">
            <div className="mb-1 text-xs font-medium text-indigo-600 dark:text-indigo-400">
              assistant · {selectedModel} (streaming...)
            </div>
            <div className="whitespace-pre-wrap">{streamingText || "Thinking..."}</div>
          </article>
        )}
      </section>

      <form onSubmit={handleSubmit} className="border-t border-slate-200 p-4 dark:border-slate-800">
        <div className="mx-auto flex max-w-3xl items-end gap-2">
          <label htmlFor="chat-composer" className="sr-only">
            Message input
          </label>
          <textarea
            id="chat-composer"
            rows={2}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={streaming}
            placeholder="Write a message... (Enter to send, Shift+Enter for newline)"
            className="flex-1 resize-none rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-900"
          />
          {streaming ? (
            <button
              type="button"
              onClick={stopChatStream}
              aria-label="Stop generation"
              className="inline-flex items-center gap-1.5 rounded-xl bg-red-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-red-500 focus:outline-none focus:ring-2 focus:ring-red-500"
            >
              <Square className="h-4 w-4" />
              <span>Stop</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={!draft.trim()}
              aria-label="Send message"
              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              <Send className="h-4 w-4" />
              <span>Send</span>
            </button>
          )}
        </div>
      </form>
    </main>
  );
}
