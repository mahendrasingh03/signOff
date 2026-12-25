import { Fragment, type ReactNode } from "react";

/**
 * Renders the Markdown agents write. It builds React elements and never sets raw HTML, so text
 * from a web page or a model cannot inject markup.
 */
const INLINE = /(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^\s)]+\)|<https?:\/\/[^\s>]+>)/g;

function inline(text: string): ReactNode {
  return text.split(INLINE).map((part, i) => {
    if (i % 2 === 0) return part;
    if (part.startsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("*")) return <em key={i}>{part.slice(1, -1)}</em>;
    if (part.startsWith("`")) return <code key={i} className="rounded bg-paper px-1 text-[0.9em]">{part.slice(1, -1)}</code>;
    const link = part.match(/^\[(.+)\]\((.+)\)$/);
    const url = link?.[2] ?? part.slice(1, -1);
    return (
      <a key={i} href={url} target="_blank" rel="noopener noreferrer nofollow" className="text-route underline wrap-anywhere">
        {link?.[1] ?? url}
      </a>
    );
  });
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const LIST = /^\s*([-*]|\d+\.)\s+/;
const BLOCK = /^(#{1,6}\s|```|\||>|\s*([-*]|\d+\.)\s)/;

export function Markdown({ children }: { children: string }) {
  const lines = children.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  const take = (matches: (line: string) => boolean) => {
    const taken: string[] = [];
    while (i < lines.length && matches(lines[i]!)) taken.push(lines[i++]!);
    return taken;
  };

  while (i < lines.length) {
    const line = lines[i]!;
    const key = i;
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (!line.trim()) {
      i++;
    } else if (heading) {
      i++;
      const level = heading[1]!.length;
      const Tag = level === 1 ? "h2" : level === 2 ? "h3" : "h4";
      const size = level === 1 ? "text-2xl" : level === 2 ? "mt-8 text-lg" : "mt-5 text-base";
      blocks.push(<Tag key={key} className={`font-bold ${size}`}>{inline(heading[2]!)}</Tag>);
    } else if (line.startsWith("```")) {
      i++;
      const code = take((l) => !l.startsWith("```"));
      i++;
      blocks.push(<pre key={key} className="overflow-x-auto rounded-md bg-paper p-3 text-sm">{code.join("\n")}</pre>);
    } else if (line.startsWith("|") && /^[|\s:-]+$/.test(lines[i + 1] ?? "")) {
      const [head, , ...rows] = take((l) => l.startsWith("|"));
      blocks.push(
        <div key={key} className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead><tr>{cells(head!).map((c, n) => <th key={n} className="border-b border-muted py-2 pr-4 font-semibold">{inline(c)}</th>)}</tr></thead>
            <tbody>{rows.map((r, n) => (
              <tr key={n}>{cells(r).map((c, m) => <td key={m} className="border-b border-line py-2 pr-4 align-top">{inline(c)}</td>)}</tr>
            ))}</tbody>
          </table>
        </div>,
      );
    } else if (LIST.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const items = take((l) => LIST.test(l) && /^\s*\d/.test(l) === ordered);
      const Tag = ordered ? "ol" : "ul";
      blocks.push(
        <Tag key={key} start={ordered ? parseInt(line, 10) : undefined} className={`space-y-1.5 pl-6 ${ordered ? "list-decimal" : "list-disc"}`}>
          {items.map((item, n) => <li key={n}>{inline(item.replace(LIST, ""))}</li>)}
        </Tag>,
      );
    } else if (line.startsWith(">")) {
      const quote = take((l) => l.startsWith(">")).map((l) => l.slice(1).trim()).join(" ");
      blocks.push(<blockquote key={key} className="border-l-2 border-line pl-4 text-muted">{inline(quote)}</blockquote>);
    } else {
      i++;
      const more = take((l) => l.trim() !== "" && !BLOCK.test(l));
      blocks.push(<p key={key}>{inline([line, ...more].join(" "))}</p>);
    }
  }
  return <div className="max-w-[75ch] space-y-3 leading-relaxed wrap-anywhere">{blocks.map((b, n) => <Fragment key={n}>{b}</Fragment>)}</div>;
}
