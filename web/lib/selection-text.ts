/**
 * The text of a selection in a rendered message, as the learner meant it.
 *
 * Rendered KaTeX reads back as Unicode glyphs that match nothing the model
 * wrote; these helpers put the original TeX back so a quoted passage carries
 * the same Markdown the message was written in.
 */

import { truncateAtCodePointBoundary } from "@/lib/text-codepoints";

export const MAX_SELECTED_TEXT_LENGTH = 12_000;

/** Collapse selection-only whitespace while preserving paragraph breaks. */
export function normalizeSelectedText(value: string, preserveTabs = false): string {
  const normalized = value
    .replace(/\r\n?/g, "\n")
    .replace(preserveTabs ? /[\f\v ]+/g : /[\t\f\v ]+/g, " ")
    .replace(/ *\n */g, "\n")
    .replace(/\n{3,}/g, "\n\n");
  // Leading and trailing tabs can represent empty cells at the selection edges.
  const trimmed = preserveTabs ? normalized.replace(/^[^\S\t]+|[^\S\t]+$/g, "") : normalized.trim();
  return truncateAtCodePointBoundary(trimmed, MAX_SELECTED_TEXT_LENGTH);
}

/** Wrap KaTeX's raw TeX annotation in the Markdown math delimiters we store. */
export function wrapLatexSource(tex: string, display: boolean): string {
  const body = tex.trim();
  if (!body) return "";
  return display ? `$$${body}$$` : `$${body}$`;
}

/** Read the original TeX embedded by KaTeX's default htmlAndMathml output. */
export function extractTexAnnotation(root: ParentNode): string | null {
  const annotation = root.querySelector(
    'annotation[encoding="application/x-tex"]',
  );
  const text = annotation?.textContent?.trim() ?? "";
  return text || null;
}

/** Test helper for the annotation emitted by KaTeX renderToString. */
export function extractTexAnnotationFromHtml(html: string): string | null {
  const match = html.match(
    /<annotation\b[^>]*\bencoding\s*=\s*["']application\/x-tex["'][^>]*>([\s\S]*?)<\/annotation>/i,
  );
  if (!match) return null;
  return decodeXmlText(match[1]).trim() || null;
}

/** Prefer original LaTeX over rendered KaTeX glyphs in a DOM selection. */
export function textFromDomSelection(selection: Selection | null, tableSeparators = false): string {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
    return "";
  }
  return rewriteRangePreferringKatexLatex(selection.getRangeAt(0), tableSeparators);
}

function rewriteRangePreferringKatexLatex(range: Range, tableSeparators: boolean): string {
  const roots = intersectingKatexRoots(range);
  if (roots.length === 0) return normalizeSelectedText(range.toString(), tableSeparators);

  if (roots.length === 1) {
    const root = roots[0];
    const start = nodeElement(range.startContainer);
    const end = nodeElement(range.endContainer);
    if (start && end && root.contains(start) && root.contains(end)) {
      const tex = extractTexAnnotation(root);
      if (tex) return normalizeSelectedText(wrapLatexSource(tex, isDisplayKatex(root)), tableSeparators);
    }
  }

  const holder = document.createElement("div");
  holder.appendChild(range.cloneContents());
  const cloned = Array.from(
    holder.querySelectorAll(".katex-display, .katex"),
  ).filter(
    (element) =>
      !(
        element.classList.contains("katex") && element.closest(".katex-display")
      ),
  );

  cloned.forEach((element, index) => {
    const live = roots[index] ?? null;
    const tex =
      (live ? extractTexAnnotation(live) : null) ||
      extractTexAnnotation(element);
    if (!tex) return;
    element.replaceWith(
      document.createTextNode(
        wrapLatexSource(tex, isDisplayKatex(live ?? element)),
      ),
    );
  });

  if (!tableSeparators) return normalizeSelectedText(holder.textContent ?? range.toString());
  return textWithTableSeparators(holder);
}

function textWithTableSeparators(holder: HTMLDivElement): string {
  const cellsText = (cells: Iterable<Element>) =>
    normalizeSelectedText(Array.from(cells, cell => cell.textContent ?? "").join("\t"), true);
  const rowsText = (rows: Iterable<HTMLTableRowElement>) =>
    Array.from(rows, row => cellsText(row.cells)).join("\n");
  const tables = Array.from(holder.querySelectorAll("table")).filter(table => !table.parentElement?.closest("table"));

  // Range.cloneContents omits the common ancestor, so a selection wholly
  // inside a table can start with bare rows or cells.
  if (!tables.length) {
    const rows = holder.querySelectorAll("tr");
    if (rows.length) return truncateAtCodePointBoundary(rowsText(rows), MAX_SELECTED_TEXT_LENGTH);
    const cells = holder.querySelectorAll("th, td");
    return cellsText(cells.length ? cells : [holder]);
  }

  // Keep structural row breaks out of prose normalization, which intentionally
  // trims boundary whitespace and folds repeated paragraph breaks.
  const prose = holder.ownerDocument.createRange();
  prose.selectNodeContents(holder);
  const parts: string[] = [];
  const appendProse = () => {
    const text = normalizeSelectedText(prose.toString(), true);
    if (text) parts.push(text);
  };
  for (const table of tables) {
    prose.setEndBefore(table);
    appendProse();
    parts.push(rowsText(table.rows));
    prose.setStartAfter(table);
  }
  prose.setEnd(holder, holder.childNodes.length);
  appendProse();
  return truncateAtCodePointBoundary(parts.join("\n\n"), MAX_SELECTED_TEXT_LENGTH);
}

function intersectingKatexRoots(range: Range): Element[] {
  const scope = nodeElement(range.commonAncestorContainer);
  if (!scope) return [];
  const searchRoot =
    scope.closest("[data-chat-message-id], .md-renderer, .prose") ?? scope;
  return Array.from(
    searchRoot.querySelectorAll(".katex-display, .katex"),
  ).filter((element) => {
    if (
      element.classList.contains("katex") &&
      element.closest(".katex-display")
    ) {
      return false;
    }
    try {
      return range.intersectsNode(element);
    } catch {
      return false;
    }
  });
}

function isDisplayKatex(root: Element): boolean {
  return (
    root.classList.contains("katex-display") ||
    Boolean(root.closest(".katex-display"))
  );
}

function nodeElement(node: Node): Element | null {
  return node.nodeType === Node.ELEMENT_NODE
    ? (node as Element)
    : node.parentElement;
}

function decodeXmlText(value: string): string {
  return value
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, "&");
}
