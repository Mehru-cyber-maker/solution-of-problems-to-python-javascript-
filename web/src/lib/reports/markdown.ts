/**
 * The small Markdown subset the backend's reports use (backend/agent/tools/report.py): headings, paragraphs,
 * pipe tables, bullet lists (one level of nesting), block quotes, **bold**, _italic_, `code`, and `msg:<id>`
 * citations. It is parsed into a tree that the page and the PDF render as their own elements, so no report
 * text is ever turned into HTML (CLAUDE.md: reports are rendered as Markdown without raw HTML).
 */

export type Inline =
  | { t: "text"; v: string }
  | { t: "strong"; c: Inline[] }
  | { t: "em"; c: Inline[] }
  | { t: "code"; v: string }
  | { t: "cite"; id: string };

export type Block =
  | { t: "h"; level: 1 | 2 | 3; c: Inline[] }
  | { t: "p"; c: Inline[] }
  | { t: "table"; head: Inline[][]; rows: Inline[][][] }
  | { t: "ul"; items: { c: Inline[]; sub: Inline[][] }[] }
  | { t: "quote"; lines: Inline[][] };

const CITE = /msg:(\d+-\d+)/g;

function citations(text: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const m of text.matchAll(CITE)) {
    if (m.index === undefined || !m[1]) continue;
    if (m.index > last) out.push({ t: "text", v: text.slice(last, m.index) });
    out.push({ t: "cite", id: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push({ t: "text", v: text.slice(last) });
  return out;
}

/** Inline markup: code spans first (their content is literal), then bold, italic and citations. */
export function inline(text: string): Inline[] {
  const out: Inline[] = [];
  const re = /`([^`]+)`|\*\*(.+?)\*\*|(?<![\w\\])_(.+?)_(?!\w)/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index === undefined) continue;
    if (m.index > last) out.push(...citations(text.slice(last, m.index)));
    if (m[1] !== undefined) out.push({ t: "code", v: m[1] });
    else if (m[2] !== undefined) out.push({ t: "strong", c: inline(m[2]) });
    else if (m[3] !== undefined) out.push({ t: "em", c: inline(m[3]) });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(...citations(text.slice(last)));
  return out;
}

function cells(row: string): string[] {
  const body = row
    .trim()
    .replace(/^\|/, "")
    .replace(/(?<!\\)\|$/, "");
  return body.split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
}

const isSeparator = (line: string) =>
  /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line);

export function parseMarkdown(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i] ?? "";
    if (!line.trim()) {
      i++;
      continue;
    }
    const h = /^(#{1,3})\s+(.*)$/.exec(line);
    if (h) {
      blocks.push({ t: "h", level: (h[1]?.length ?? 1) as 1 | 2 | 3, c: inline(h[2] ?? "") });
      i++;
      continue;
    }
    if (line.trim().startsWith("|") && isSeparator(lines[i + 1] ?? "")) {
      const head = cells(line).map(inline);
      const rows: Inline[][][] = [];
      i += 2;
      while (i < lines.length && (lines[i] ?? "").trim().startsWith("|")) {
        rows.push(cells(lines[i] ?? "").map(inline));
        i++;
      }
      blocks.push({ t: "table", head, rows });
      continue;
    }
    if (/^- /.test(line)) {
      const items: { c: Inline[]; sub: Inline[][] }[] = [];
      while (i < lines.length && /^(- |\s{2,}- )/.test(lines[i] ?? "")) {
        const l = lines[i] ?? "";
        if (/^- /.test(l)) items.push({ c: inline(l.slice(2)), sub: [] });
        else items.at(-1)?.sub.push(inline(l.replace(/^\s+- /, "")));
        i++;
      }
      blocks.push({ t: "ul", items });
      continue;
    }
    if (line.startsWith(">")) {
      const quote: Inline[][] = [];
      while (i < lines.length && (lines[i] ?? "").startsWith(">")) {
        quote.push(inline((lines[i] ?? "").replace(/^>\s?/, "")));
        i++;
      }
      blocks.push({ t: "quote", lines: quote });
      continue;
    }
    const para: string[] = [];
    while (i < lines.length) {
      const l = lines[i] ?? "";
      if (!l.trim() || /^(#{1,3}\s|- |>|\|)/.test(l)) break;
      para.push(l.trim());
      i++;
    }
    blocks.push({ t: "p", c: inline(para.join(" ")) });
  }
  return blocks;
}

/** Plain text of inline content (for PDF table cells and accessible names). */
export function plain(c: readonly Inline[]): string {
  return c
    .map((x) =>
      x.t === "text" || x.t === "code" ? x.v : x.t === "cite" ? `msg:${x.id}` : plain(x.c),
    )
    .join("");
}
