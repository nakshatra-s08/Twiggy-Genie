import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const MARKDOWN_COMPONENTS: Components = {
  p: ({ children }) => <p className="mb-3 last:mb-0 leading-relaxed">{children}</p>,
  strong: ({ children }) => (
    <strong className="font-medium" style={{ color: "var(--ink)" }}>
      {children}
    </strong>
  ),
  em: ({ children }) => <em className="not-italic" style={{ color: "var(--ink-secondary)" }}>{children}</em>,
  h1: ({ children }) => (
    <h1 className="mb-2 mt-4 first:mt-0 text-base font-medium" style={{ color: "var(--ink)" }}>
      {children}
    </h1>
  ),
  h2: ({ children }) => (
    <h2 className="mb-2 mt-3 first:mt-0 text-sm font-medium" style={{ color: "var(--ink)" }}>
      {children}
    </h2>
  ),
  h3: ({ children }) => (
    <h3 className="mb-1 mt-3 first:mt-0 text-sm font-medium" style={{ color: "var(--ink)" }}>
      {children}
    </h3>
  ),
  ul: ({ children }) => <ul className="mb-3 last:mb-0 list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="mb-3 last:mb-0 list-decimal space-y-1 pl-5">{children}</ol>,
  li: ({ children }) => <li className="leading-relaxed pl-1">{children}</li>,
  code: ({ className, children }) => {
    const isBlock = Boolean(className?.includes("language-"));
    if (isBlock) {
      return (
        <code
          className="block overflow-x-auto rounded-lg border px-3 py-2 text-xs leading-relaxed"
          style={{
            fontFamily: "var(--font-mono)",
            backgroundColor: "var(--surface-hover)",
            borderColor: "var(--border)",
            color: "var(--ink)",
          }}
        >
          {children}
        </code>
      );
    }
    return (
      <code
        className="rounded border px-1.5 py-0.5 text-xs tabular-nums"
        style={{
          fontFamily: "var(--font-mono)",
          backgroundColor: "var(--surface-hover)",
          borderColor: "var(--border)",
          color: "var(--ink-secondary)",
        }}
      >
        {children}
      </code>
    );
  },
  pre: ({ children }) => <pre className="my-2 overflow-x-auto">{children}</pre>,
  blockquote: ({ children }) => (
    <blockquote
      className="my-2 border-l-2 pl-3"
      style={{ borderColor: "var(--border-strong)", color: "var(--ink-secondary)" }}
    >
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-4" style={{ borderColor: "var(--border)" }} />,
  table: ({ children }) => (
    <div className="my-3 overflow-x-auto rounded-lg border" style={{ borderColor: "var(--border)" }}>
      <table className="w-full border-collapse text-left text-xs">{children}</table>
    </div>
  ),
  thead: ({ children }) => (
    <thead style={{ backgroundColor: "var(--surface-hover)", color: "var(--ink)" }}>{children}</thead>
  ),
  th: ({ children }) => (
    <th className="border-b px-3 py-2 font-medium" style={{ borderColor: "var(--border)" }}>
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="border-b px-3 py-2 last:border-b-0" style={{ borderColor: "var(--border)" }}>
      {children}
    </td>
  ),
  a: ({ href, children }) => (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="underline decoration-dotted underline-offset-2"
      style={{ color: "var(--accent)" }}
    >
      {children}
    </a>
  ),
};

/** Safe Markdown renderer for Genie assistant messages (no dangerouslySetInnerHTML). */
export function MarkdownMessage({ content }: { content: string }) {
  return (
    <div className="text-sm leading-relaxed break-words">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={MARKDOWN_COMPONENTS}>
        {content}
      </ReactMarkdown>
    </div>
  );
}
