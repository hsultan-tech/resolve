// A source document with one quoted span highlighted.
//
// Document text is UNTRUSTED input. It is rendered only as React text nodes
// (React escapes them), never as HTML, so nothing in a document can run or
// restyle the page.

interface Props {
  text: string;
  start?: number;
  end?: number;
}

export function SourceText({ text, start, end }: Props) {
  const valid = start !== undefined && end !== undefined && start >= 0 && end > start && end <= text.length;
  if (!valid) return <pre className="document">{text}</pre>;
  return (
    <pre className="document">
      {text.slice(0, start)}
      <mark>{text.slice(start, end)}</mark>
      {text.slice(end)}
    </pre>
  );
}
