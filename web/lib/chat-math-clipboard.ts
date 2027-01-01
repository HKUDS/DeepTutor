import type { renderToString } from "katex";
import { MAX_SELECTED_TEXT_LENGTH } from "@/lib/selection-text";

export const CHAT_MATH_CLIPBOARD_TYPE = "application/x-deeptutor-chat-math";

export const CHAT_INLINE_CODE_CLASS = "md-inline-code rounded bg-[var(--muted)] px-1.5 py-0.5 font-mono text-[0.875em] text-[var(--foreground)]";
const renderedCode = new WeakMap<Element, { html: string; value: string; language: string }>();

/** Record the renderer's own presentation, including theme and gutter markup. */
export function rememberChatCode(node: Element | null, value: string, language: string): void {
  if (node) renderedCode.set(node, { html: node.outerHTML, value, language });
}
const CLIPBOARD_VERSION = 3;
const MAX_PAYLOAD_LENGTH = 64_000;
const MAX_BLOCKS = 256;
const MAX_PARTS = 512;
const MAX_FORMULAS = 64;
const MAX_FORMULA_LENGTH = 2_048;

type ClipboardPart = { kind: "text" | "code" | "inlineMath"; value: string };
const TABLE_ALIGNMENTS = ["left", "center", "right"] as const;
type TableAlignment = (typeof TABLE_ALIGNMENTS)[number];
type ClipboardBlock =
  | { kind: "paragraph"; parts: ClipboardPart[] }
  | { kind: "table"; rows: ClipboardPart[][][]; alignments?: (TableAlignment | null)[] }
  | { kind: "displayMath"; value: string }
  | { kind: "codeBlock"; value: string; language: string };

/** Reconstruct complete Markdown blocks, with clipped prose around a complete table. */
export function encodeChatMathSelection(
  range: Range,
  renderMath: typeof renderToString | undefined,
): { plain: string; custom: string } | null {
  if (!renderMath) return null;
  const ancestor = range.commonAncestorContainer;
  const element = ancestor instanceof Element ? ancestor : ancestor.parentElement;
  const renderer = element?.closest(".md-renderer");
  if (!renderer || range.collapsed) return null;
  const start = rendererOffset(renderer, range.startContainer, range.startOffset, false);
  const end = rendererOffset(renderer, range.endContainer, range.endOffset, true);
  const first = start === null ? clipParagraph(renderer, range, false) : null;
  const last = end === null ? clipParagraph(renderer, range, true) : null;
  const from = first ? first.index + 1 : start;
  const to = last ? last.index : end;
  if (from === null || to === null || from > to) return null;

  const blocks: ClipboardBlock[] = [];
  const nodes = Array.from(renderer.childNodes).slice(from, to);
  if (first?.node.textContent) nodes.unshift(first.node);
  if (last?.node.textContent) nodes.push(last.node);
  for (const node of nodes) {
    if (node instanceof Text && !node.data.trim()) continue;
    const block = readBlock(node, renderMath);
    if (!block) return null;
    blocks.push(block);
  }
  if ((first || last) && !blocks.some(block => block.kind === "table")) return null;
  const projection = projectClipboardBlocks(blocks);
  if (!projection) return null;
  const { plain } = projection;
  const custom = JSON.stringify({ version: CLIPBOARD_VERSION, blocks });
  return custom.length <= MAX_PAYLOAD_LENGTH ? { plain, custom } : null;
}

function clipParagraph(renderer: Element, range: Range, end: boolean) {
  const boundary = end ? range.endContainer : range.startContainer;
  const paragraph = boundary instanceof Text ? boundary.parentElement : boundary;
  if (!(paragraph instanceof Element) || !paragraph.matches("p") || paragraph.parentElement !== renderer) return null;
  const clipped = range.cloneRange();
  if (end) clipped.setStart(paragraph, 0);
  else clipped.setEnd(paragraph, paragraph.childNodes.length);
  const node = paragraph.cloneNode(false) as ChildNode;
  node.appendChild(clipped.cloneContents());
  return { node, index: Array.from(renderer.childNodes).indexOf(paragraph) };
}

function rendererOffset(renderer: Element, node: Node, offset: number, end: boolean): number | null {
  while (node !== renderer) {
    const parent = node.parentNode;
    const length = node instanceof Text ? node.length : node.childNodes.length;
    if (!parent || offset !== (end ? length : 0)) return null;
    offset = Array.from(parent.childNodes).indexOf(node as ChildNode) + Number(end);
    node = parent;
  }
  return offset;
}

function clipboardLineEndings(value: string): string {
  return value.replace(/\r\n?/g, "\n");
}

type AttrRules = Record<string, string | RegExp>;

function hasOnlyAttributes(node: Element, rules: AttrRules): boolean {
  return Array.from(node.attributes).every(({ name, value }) => {
    const rule = Object.hasOwn(rules, name) ? rules[name] : undefined;
    return typeof rule === "string" ? rule === value : rule?.test(value) === true;
  });
}

const paragraphAttributes = { dir: "auto", "data-source-line": /^\d+$/ };
const inlineCodeAttributes = { dir: "ltr", class: CHAT_INLINE_CODE_CLASS };
const codeShellAttributes = {
  dir: "ltr", class: "learning-text-excluded", "data-chat-copy-code-shell": "true", "data-source-line": /^\d+$/,
};

/** Verify the entire KaTeX subtree, including MathML and generated styles. */
function renderedTex(node: Element, displayMode: boolean, renderMath: typeof renderToString): string | null {
  const tex = node.querySelector('annotation[encoding="application/x-tex"]')?.textContent;
  if (!tex?.trim() || tex.length > MAX_FORMULA_LENGTH) return null;
  try {
    const template = node.ownerDocument.createElement("template");
    template.innerHTML = renderMath(tex, { displayMode, strict: "ignore" });
    const expected = template.content.firstElementChild;
    if (!expected) return null;
    if (node.getAttribute("dir") === "ltr") expected.setAttribute("dir", "ltr");
    const actual = node.cloneNode(true) as Element;
    for (const root of [actual, expected]) {
      for (const el of root.querySelectorAll("[style]")) {
        if (!el.getAttribute("style")!.trim()) el.removeAttribute("style");
      }
      for (const el of root.querySelectorAll("math, svg")) {
        // React and the HTML parser store this declaration in different
        // attribute namespaces. Validate the declaration before omitting it.
        const expectedNamespace = el.localName === "math"
          ? "http://www.w3.org/1998/Math/MathML" : "http://www.w3.org/2000/svg";
        const namespace = el.getAttributeNode("xmlns");
        if (el.namespaceURI !== expectedNamespace || namespace?.value !== expectedNamespace ||
            (namespace.namespaceURI !== null && namespace.namespaceURI !== "http://www.w3.org/2000/xmlns/")) return null;
        el.removeAttributeNode(namespace);
      }
    }
    // Accept React's serialization of the reference style without parsing
    // live declarations, which could discard unknown or invalid additions.
    const actualChildren = actual.querySelectorAll("*");
    for (const [index, el] of Array.from(expected.querySelectorAll<HTMLElement | SVGElement>("*")).entries()) {
      const style = el.getAttribute("style");
      if (style && el.style.cssText && el.style.cssText === actualChildren[index]?.getAttribute("style")) {
        el.setAttribute("style", el.style.cssText);
      }
    }
    return actual.isEqualNode(expected) ? clipboardLineEndings(tex) : null;
  } catch {
    return null;
  }
}

function readInline(node: Element, renderMath: typeof renderToString): ClipboardPart[] | null {
  const parts: ClipboardPart[] = [];
  for (const child of node.childNodes) {
    if (child instanceof Text) {
      if (child.data) parts.push({ kind: "text", value: clipboardLineEndings(child.data) });
    } else if (child instanceof Element && child.matches("span.katex")) {
      const tex = renderedTex(child, false, renderMath);
      if (!tex) return null;
      parts.push({ kind: "inlineMath", value: tex });
    } else if (child instanceof Element && child.matches("code") && hasOnlyAttributes(child, inlineCodeAttributes) &&
        Array.from(child.childNodes).every(part => part instanceof Text) && child.textContent) {
      parts.push({ kind: "code", value: clipboardLineEndings(child.textContent) });
    } else {
      return null;
    }
  }
  return parts;
}

function tableChildren(node: Element): Element[] | null {
  return Array.from(node.childNodes).every(child =>
    child instanceof Element || (child instanceof Text && !child.data.trim()))
    ? Array.from(node.children)
    : null;
}

/** Only a rectangular Markdown table with a single header row fits this fragment. */
function readTable(wrapper: Element, renderMath: typeof renderToString): ClipboardBlock | null {
  if (!wrapper.matches("div") || !hasOnlyAttributes(wrapper, {
    class: /^overflow-x-auto rounded-lg border border-\[var\(--border\)\] shadow-sm my-[124]$/,
    "data-source-line": /^\d+$/,
  })) return null;
  const tables = tableChildren(wrapper);
  const table = tables?.[0];
  if (tables?.length !== 1 || !table?.matches("table") || !hasOnlyAttributes(table, {
    class: "min-w-full divide-y divide-[var(--border)] text-sm",
  })) return null;
  const sections = tableChildren(table);
  if (!sections?.length || sections.length > 2) return null;
  const [head, body] = sections;
  if (!head?.matches("thead") || !hasOnlyAttributes(head, { class: "bg-[var(--muted)]" }) ||
      (body && (!body.matches("tbody") ||
        !hasOnlyAttributes(body, { class: "divide-y divide-[var(--border)] bg-[var(--card)]" })))) return null;
  const headers = tableChildren(head);
  const bodyRows = body ? tableChildren(body) : [];
  if (headers?.length !== 1 || !bodyRows) return null;

  const rows: ClipboardPart[][][] = [];
  const alignments: (TableAlignment | null)[] = [];
  for (const row of [...headers, ...bodyRows]) {
    if (!row.matches("tr") || !hasOnlyAttributes(row, {
      class: "transition-colors hover:bg-[var(--muted)]/60",
    })) return null;
    const cells = tableChildren(row);
    if (!cells?.length || (rows.length && cells.length !== rows[0].length)) return null;
    const parts: ClipboardPart[][] = [];
    for (const [column, cell] of cells.entries()) {
      const header = rows.length === 0;
      const style = cell.getAttribute("style");
      const alignment = TABLE_ALIGNMENTS.find(value => style === `text-align: ${value};`) ?? null;
      if (style !== null && !alignment) return null;
      if (!cell.matches(header ? "th" : "td") || !hasOnlyAttributes(cell, {
        dir: "auto",
        ...(style !== null ? { style } : {}),
        class: header
          ? /^border-b border-\[var\(--border\)\] text-start font-semibold text-\[var\(--foreground\)\] (px-1\.5 py-1|px-2 py-1\.5|px-3 py-2)$/
          : /^border-b border-\[var\(--border\)\] text-\[var\(--muted-foreground\)\] (px-1\.5 py-1|px-2 py-1\.5|px-3 py-2)$/,
      })) return null;
      if (header) alignments.push(alignment);
      else if (alignment !== alignments[column]) return null;
      const content = readInline(cell, renderMath);
      if (!content) return null;
      parts.push(content);
    }
    rows.push(parts);
  }
  return alignments.some(Boolean) ? { kind: "table", rows, alignments } : { kind: "table", rows };
}

function readBlock(node: ChildNode, renderMath: typeof renderToString): ClipboardBlock | null {
  if (!(node instanceof Element)) return null;
  if (node.matches("span.katex-display")) {
    const tex = renderedTex(node, true, renderMath);
    return tex ? { kind: "displayMath", value: tex } : null;
  }
  if (node.matches("p") && hasOnlyAttributes(node, paragraphAttributes)) {
    const parts = readInline(node, renderMath);
    return parts && { kind: "paragraph", parts };
  }
  if (node.firstElementChild?.matches("table")) return readTable(node, renderMath);

  let wrapper = node;
  while (wrapper.matches("div[data-chat-copy-code-shell]")) {
    if (!hasOnlyAttributes(wrapper, codeShellAttributes) || wrapper.childNodes.length !== 1 || !wrapper.firstElementChild) return null;
    wrapper = wrapper.firstElementChild;
  }
  const rendered = renderedCode.get(wrapper);
  if (rendered) {
    return rendered.html === wrapper.outerHTML
      ? { kind: "codeBlock", value: clipboardLineEndings(rendered.value), language: rendered.language }
      : null;
  }
  if (!wrapper.matches("pre") || !hasOnlyAttributes(wrapper, { dir: "ltr" })) return null;
  const code = wrapper.firstChild;
  if (!(code instanceof Element) || !code.matches("code") || wrapper.childNodes.length !== 1 ||
      !hasOnlyAttributes(code, { dir: "ltr" })) return null;
  if (Array.from(code.childNodes).some(child => !(child instanceof Text))) return null;
  return { kind: "codeBlock", value: clipboardLineEndings(code.textContent ?? ""), language: "text" };
}

/** A custom MIME is a hint only. Preserve the editor's handling of richer clipboard data. */
export function readChatMathClipboard(data: DataTransfer | null): ClipboardBlock[] | null {
  if (!data || data.files.length || data.types.length !== 2 ||
      !data.types.includes("text/plain") || !data.types.includes(CHAT_MATH_CLIPBOARD_TYPE)) {
    return null;
  }
  const plain = data.getData("text/plain");
  const raw = data.getData(CHAT_MATH_CLIPBOARD_TYPE);
  if (!plain || plain.length > MAX_SELECTED_TEXT_LENGTH * 2 || !raw ||
      raw.length > MAX_PAYLOAD_LENGTH) return null;
  try {
    const payload: unknown = JSON.parse(raw);
    if (!isRecord(payload) || Object.keys(payload).length !== 2 || payload.version !== CLIPBOARD_VERSION) return null;
    const projection = projectClipboardBlocks(payload.blocks);
    if (projection?.plain === clipboardLineEndings(plain)) return projection.blocks;
  } catch {
    // Malformed custom data follows the normal paste path.
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Both clipboard formats use the same literal text, with LF block separators. */
function projectClipboardBlocks(value: unknown): { plain: string; blocks: ClipboardBlock[] } | null {
  if (!Array.isArray(value) || !value.length || value.length > MAX_BLOCKS) return null;
  let length = 0;
  let partCount = 0;
  let formulaCount = 0;
  const projected: string[] = [];
  const checkText = (text: unknown): text is string => {
    if (typeof text !== "string" || !text.length || text.includes("\r")) return false;
    length += text.length;
    return length <= MAX_SELECTED_TEXT_LENGTH;
  };
  const addText = (text: unknown) => {
    if (!checkText(text)) return false;
    projected.push(text);
    return true;
  };
  const addFormula = (text: unknown, display: boolean) => {
    if (!checkText(text) || text.length > MAX_FORMULA_LENGTH || !text.trim() ||
        ++formulaCount > MAX_FORMULAS) return false;
    const delimiter = display ? "$$" : "$";
    projected.push(delimiter + text + delimiter);
    return true;
  };
  const addParts = (parts: unknown): boolean => {
    if (!Array.isArray(parts)) return false;
    partCount += parts.length;
    return partCount <= MAX_PARTS && parts.every(part => isRecord(part) && Object.keys(part).length === 2 &&
      (part.kind === "inlineMath" ? addFormula(part.value, false)
        : (part.kind === "text" || part.kind === "code") && addText(part.value)));
  };

  let cellCount = 0;
  for (const block of value) {
    if (!isRecord(block)) return null;
    const hasAlignments = block.kind === "table" && Object.hasOwn(block, "alignments");
    if (Object.keys(block).length !== (block.kind === "codeBlock" || hasAlignments ? 3 : 2)) return null;
    if (projected.length) projected.push("\n\n");
    switch (block.kind) {
      case "displayMath":
        if (!addFormula(block.value, true)) return null;
        break;
      case "codeBlock":
        if (typeof block.language !== "string" || !/^[\w+#.-]{1,64}$/.test(block.language) ||
            !addText(block.value)) return null;
        break;
      case "paragraph":
        if (!Array.isArray(block.parts) || !block.parts.length || !addParts(block.parts)) return null;
        break;
      case "table": {
        if (!Array.isArray(block.rows) || !block.rows.length) return null;
        const width = Array.isArray(block.rows[0]) ? block.rows[0].length : 0;
        if (!width || (cellCount += width * block.rows.length) > MAX_PARTS) return null;
        if (hasAlignments && (!Array.isArray(block.alignments) || block.alignments.length !== width ||
            !block.alignments.every(value => value === null || TABLE_ALIGNMENTS.some(alignment => alignment === value)))) return null;
        for (const [rowIndex, row] of block.rows.entries()) {
          if (!Array.isArray(row) || row.length !== width) return null;
          if (rowIndex) projected.push("\n");
          for (const [columnIndex, cell] of row.entries()) {
            if (columnIndex) projected.push("\t");
            if (!addParts(cell)) return null;
          }
        }
        break;
      }
      default:
        return null;
    }
  }
  const plain = projected.join("");
  return formulaCount > 0 && plain.length <= MAX_SELECTED_TEXT_LENGTH
    ? { plain, blocks: value as ClipboardBlock[] }
    : null;
}
