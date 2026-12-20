import Markdown from "react-markdown";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import remarkGfm from "remark-gfm";

const SAFE_SCHEMA = {
  ...defaultSchema,
  tagNames: (defaultSchema.tagNames ?? []).filter(
    (tag) => !["img", "video", "audio", "source", "iframe", "object", "embed"].includes(tag),
  ),
};

interface SanitizedMarkdownProps {
  content: string;
}

export function SanitizedMarkdown({ content }: SanitizedMarkdownProps) {
  return (
    <div className="prose prose-sm max-w-none dark:prose-invert">
      <Markdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeSanitize, SAFE_SCHEMA]]}
        components={{
          img: () => null,
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-0.5 text-indigo-600 underline hover:text-indigo-500 dark:text-indigo-400"
            >
              <span>{children}</span>
              <span aria-label="external link" className="text-[10px]">
                ↗
              </span>
            </a>
          ),
        }}
      >
        {content}
      </Markdown>
    </div>
  );
}
