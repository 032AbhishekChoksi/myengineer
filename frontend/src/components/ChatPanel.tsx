import { Send } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";
import { useAppStore } from "../store/useAppStore";

export function ChatPanel() {
  const { projects, activeProjectId, messagesByProject, loadingMessages, sendMessage } =
    useAppStore();
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);

  const activeProject = projects.find((p) => p.id === activeProjectId) ?? null;
  const messages = activeProject ? (messagesByProject[activeProject.id] ?? []) : [];

  async function submitMessage() {
    if (!activeProject || !draft.trim() || sending) return;
    const text = draft.trim();
    setDraft("");
    setSending(true);
    try {
      await sendMessage(activeProject.id, text);
    } finally {
      setSending(false);
    }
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
      <header className="border-b border-slate-200 px-6 py-3 dark:border-slate-800">
        <h1 className="text-base font-semibold">{activeProject.name}</h1>
        {activeProject.description && (
          <p className="text-xs text-slate-500 dark:text-slate-400">{activeProject.description}</p>
        )}
      </header>

      <section
        aria-label="Conversation messages"
        className="flex-1 space-y-4 overflow-y-auto p-6"
      >
        {loadingMessages ? (
          <p className="text-sm text-slate-500">Loading messages...</p>
        ) : messages.length === 0 ? (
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
              <div className="mb-1 text-xs font-medium opacity-75">{msg.role}</div>
              <div className="whitespace-pre-wrap">{msg.content}</div>
            </article>
          ))
        )}
      </section>

      <form
        onSubmit={handleSubmit}
        className="border-t border-slate-200 p-4 dark:border-slate-800"
      >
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
            placeholder="Write a message... (Enter to send, Shift+Enter for newline)"
            className="flex-1 resize-none rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-700 dark:bg-slate-900"
          />
          <button
            type="submit"
            disabled={sending || !draft.trim()}
            aria-label="Send message"
            className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            <Send className="h-4 w-4" />
            <span>Send</span>
          </button>
        </div>
      </form>
    </main>
  );
}
