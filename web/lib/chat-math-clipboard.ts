import { extractTexAnnotation, MAX_SELECTED_TEXT_LENGTH } from "@/lib/selection-text";

export const CHAT_MATH_CLIPBOARD_TYPE = "application/x-deeptutor-chat-math";

const MATH_ROOT = ".katex-display, .katex";
const PRISM_LINE_NUMBER = ".react-syntax-highlighter-line-number";
const COPY_DECORATION = "[data-chat-copy-decoration]";
const UNSUPPORTED_CONTENT = "table,thead,tbody,tfoot,tr,td,th,button,input,img,svg,iframe,canvas,audio,video";
const CLIPBOARD_VERSION = 2;
const MAX_PAYLOAD_LENGTH = 64_000;
const MAX_BLOCKS = 256;
const MAX_PARTS = 512;
const MAX_FORMULAS = 64;
const MAX_FORMULA_LENGTH = 2_048;

type ClipboardPart = { kind: "text" | "code" | "inlineMath"; value: string };
type ClipboardBlock =
  | { kind: "paragraph"; parts: ClipboardPart[] }
  | { kind: "displayMath" | "codeBlock"; value: string };

/** Use complete math roots even if a selection starts or ends inside their glyphs. */
export function encodeChatMathSelection(range: Range): { plain: string; custom: string } | null {
  const ancestor = range.commonAncestorContainer;
  const element = ancestor instanceof Element ? ancestor : ancestor.parentElement;
  const renderer = element?.closest(".md-renderer");
  if (!renderer || element?.closest(UNSUPPORTED_CONTENT)) return null;
  if ([range.startContainer, range.endContainer].some(node =>
    (node instanceof Element ? node : node.parentElement)?.closest(`${COPY_DECORATION}, pre ${PRISM_LINE_NUMBER}`)
  )) return null;
  const formulas = Array.from(renderer.querySelectorAll(MATH_ROOT)).filter(
    element => (element.matches(".katex-display") || !element.closest(".katex-display")) &&
      range.intersectsNode(element),
  );
  if (!formulas.length || formulas.length > MAX_FORMULAS) return null;
  const expanded = range.cloneRange();
  const first = formulas[0];
  const last = formulas[formulas.length - 1];
  if (first.contains(range.startContainer)) expanded.setStartBefore(first);
  if (last.contains(range.endContainer)) expanded.setEndAfter(last);
  const projection = projectClipboardBlocks(readSelectionBlocks(expanded.cloneContents()));
  if (!projection) return null;
  const { plain, blocks } = projection;
  const custom = JSON.stringify({ version: CLIPBOARD_VERSION, blocks });
  return custom.length <= MAX_PAYLOAD_LENGTH ? { plain, custom } : null;
}

function clipboardLineEndings(value: string): string {
  return value.replace(/\r\n?/g, "\n");
}

function readSelectionBlocks(fragment: DocumentFragment): ClipboardBlock[] | null {
  const blocks: ClipboardBlock[] = [];
  let parts: ClipboardPart[] = [];
  let unsupported = false;
  const flush = () => {
    if (parts.some(part => part.kind !== "text" || part.value.trim())) {
      blocks.push({ kind: "paragraph", parts });
    }
    parts = [];
  };

  const visit = (node: ChildNode) => {
    if (node instanceof Text) {
      if (node.data) parts.push({ kind: "text", value: clipboardLineEndings(node.data) });
      return;
    }
    if (!(node instanceof Element) || node.matches(COPY_DECORATION)) return;
    if (node.matches(MATH_ROOT)) {
      const tex = extractTexAnnotation(node);
      if (!tex) {
        unsupported = true;
        return;
      }
      const value = clipboardLineEndings(tex);
      if (node.matches(".katex-display")) {
        flush();
        blocks.push({ kind: "displayMath", value });
      } else {
        parts.push({ kind: "inlineMath", value });
      }
      return;
    }
    if (node.matches("pre")) {
      flush();
      const lineNumbers = node.querySelectorAll(PRISM_LINE_NUMBER);
      if (node.querySelector(":not(code,span)") ||
          (lineNumbers.length && !node.querySelector("[data-chat-prism-code]"))) {
        unsupported = true;
        return;
      }
      // The cloned range preserves a partial code selection. Prism's gutter
      // tokens belong to presentation, including when the range spans lines.
      lineNumbers.forEach(number => number.remove());
      if (node.textContent) {
        blocks.push({ kind: "codeBlock", value: clipboardLineEndings(node.textContent) });
      }
      return;
    }
    if (node.matches("code,br")) {
      const value = node.matches("br") ? "\n" : node.textContent;
      if (value) parts.push({
        kind: node.matches("code") ? "code" : "text",
        value: clipboardLineEndings(value),
      });
      return;
    }
    // Leave rich widgets and tables to the existing copy/paste path.
    if (node.matches(UNSUPPORTED_CONTENT)) {
      unsupported = true;
      return;
    }
    const boundary = node.matches("p,div,li,blockquote,h1,h2,h3,h4,h5,h6");
    if (boundary) flush();
    node.childNodes.forEach(visit);
    if (boundary) flush();
  };

  fragment.childNodes.forEach(visit);
  flush();
  return unsupported ? null : blocks;
}

/** A custom MIME is a hint only. Preserve the editor's handling of richer clipboard data. */
export function readChatMathClipboard(data: DataTransfer | null): ClipboardBlock[] | null {
  if (!data || data.files.length || !data.types.includes(CHAT_MATH_CLIPBOARD_TYPE) ||
      data.types.some(type => type !== "text/plain" && type !== CHAT_MATH_CLIPBOARD_TYPE)) {
    return null;
  }
  const plain = data.getData("text/plain");
  const raw = data.getData(CHAT_MATH_CLIPBOARD_TYPE);
  if (!plain || plain.length > MAX_SELECTED_TEXT_LENGTH * 2 || !raw ||
      raw.length > MAX_PAYLOAD_LENGTH) return null;
  try {
    const payload: unknown = JSON.parse(raw);
    if (!isRecord(payload) || payload.version !== CLIPBOARD_VERSION) return null;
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

  for (const block of value) {
    if (!isRecord(block)) return null;
    if (projected.length) projected.push("\n\n");
    switch (block.kind) {
      case "displayMath":
        if (!addFormula(block.value, true)) return null;
        break;
      case "codeBlock":
        if (!addText(block.value)) return null;
        break;
      case "paragraph":
        if (!Array.isArray(block.parts) || !block.parts.length) return null;
        partCount += block.parts.length;
        if (partCount > MAX_PARTS || !block.parts.every(part => isRecord(part) &&
            (part.kind === "inlineMath" ? addFormula(part.value, false)
              : (part.kind === "text" || part.kind === "code") && addText(part.value)))) return null;
        break;
      default:
        return null;
    }
  }
  const plain = projected.join("");
  return formulaCount > 0 && plain.length <= MAX_SELECTED_TEXT_LENGTH
    ? { plain, blocks: value as ClipboardBlock[] }
    : null;
}
