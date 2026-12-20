import { useState } from "react";
import { HelpCircle } from "lucide-react";
import type { PendingClarification } from "../api/types";

interface ClarificationCardProps {
  clarification: PendingClarification;
  onAnswer: (answer: string) => Promise<void>;
}

export function ClarificationCard({ clarification, onAnswer }: ClarificationCardProps) {
  const [answer, setAnswer] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submit = async (val: string) => {
    const trimmed = val.trim();
    if (!trimmed) return;
    setSubmitting(true);
    try {
      await onAnswer(trimmed);
      setAnswer("");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-labelledby="clarification-title"
      className="mx-4 my-2 rounded-lg border-2 border-indigo-400 bg-indigo-50 p-3.5 shadow-sm dark:border-indigo-600 dark:bg-indigo-950/50"
    >
      <div className="flex items-start gap-2.5">
        <HelpCircle
          className="mt-0.5 h-5 w-5 shrink-0 text-indigo-600 dark:text-indigo-400"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-2">
          <h3
            id="clarification-title"
            className="text-sm font-semibold text-indigo-950 dark:text-indigo-100"
          >
            Clarification Needed
          </h3>
          <p className="whitespace-pre-wrap text-xs text-indigo-900 dark:text-indigo-200">
            {clarification.question}
          </p>
          {clarification.options_json.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {clarification.options_json.map((opt) => (
                <button
                  key={opt}
                  type="button"
                  disabled={submitting}
                  onClick={() => void submit(opt)}
                  className="rounded-md border border-indigo-300 bg-white px-2.5 py-1 text-xs font-medium text-indigo-900 hover:bg-indigo-100 dark:border-indigo-700 dark:bg-slate-900 dark:text-indigo-100"
                >
                  {opt}
                </button>
              ))}
            </div>
          )}
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void submit(answer);
                }
              }}
              placeholder="Type your answer..."
              aria-label="Clarification answer"
              className="flex-1 rounded border border-indigo-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 dark:border-indigo-700 dark:bg-slate-900 dark:text-slate-100"
            />
            <button
              type="button"
              disabled={submitting || !answer.trim()}
              onClick={() => void submit(answer)}
              className="rounded bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              Send
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
