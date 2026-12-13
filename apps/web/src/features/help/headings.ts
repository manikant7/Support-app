export interface Heading {
  id: string;
  text: string;
  /** 1 for the title of a guide. */
  level: number;
  /** Where it is in the file, counted from 1. */
  line: number;
}

/** The headings of a Markdown file, with the same IDs as on GitHub, so that links to them work in
 * both places. */
export function readHeadings(markdown: string): Heading[] {
  const headings: Heading[] = [];
  const used = new Map<string, number>();
  let isCode = false;
  markdown.split(/\r?\n/).forEach((content, index) => {
    if (/^\s*```/.test(content)) isCode = !isCode;
    const match = isCode ? null : /^(#{1,6}) +(.+?) *$/.exec(content);
    if (!match?.[1] || !match[2]) return;
    const text = match[2].replace(/[`*]/g, "");
    const slug = text
      .toLowerCase()
      .replace(/[^\p{L}\p{N}_\- ]/gu, "")
      .replaceAll(" ", "-");
    const count = used.get(slug) ?? 0;
    used.set(slug, count + 1);
    headings.push({
      id: count ? `${slug}-${count}` : slug,
      text,
      level: match[1].length,
      line: index + 1,
    });
  });
  return headings;
}
