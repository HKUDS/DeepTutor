/**
 * Rehype plugin that wraps remark-math AST nodes with a `data-mv-key` container
 * BEFORE `rehype-katex` replaces the inner `<pre><code>` / `<code>` nodes.
 *
 * Wrapping outside `<pre>` for display math preserves the `<pre><code.math-display>`
 * parent-child pair that `rehype-katex` expects, while giving ReactMarkdown a
 * clean wrapper element to attach `<MathVerifyFormulaWrapper>` badges to.
 */

import {
  computeFormulaKey,
  looksLikeVerifiableRelationTex,
} from "./math-verify-key";

interface HastText {
  type: "text";
  value: string;
}

interface HastElement {
  type: "element";
  tagName: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
}

interface HastRoot {
  type: "root";
  children?: HastNode[];
}

type HastNode =
  HastText | HastElement | HastRoot | { type: string; children?: HastNode[] };

function classListOf(node: HastElement): string[] {
  const raw = node.properties?.className;
  if (Array.isArray(raw)) return raw.map(String);
  if (typeof raw === "string") return raw.split(/\s+/).filter(Boolean);
  return [];
}

function extractPlainText(node: HastNode): string {
  if (
    node.type === "text" &&
    "value" in node &&
    typeof node.value === "string"
  ) {
    return node.value;
  }
  if (!("children" in node) || !Array.isArray(node.children)) {
    return "";
  }
  return node.children.map(extractPlainText).join("");
}

function isMathCodeElement(
  node: HastNode,
): { node: HastElement; isDisplay: boolean } | null {
  if (node.type !== "element" || (node as HastElement).tagName !== "code") {
    return null;
  }
  const el = node as HastElement;
  const classes = classListOf(el);
  const isDisplay = classes.includes("math-display");
  const isInline = classes.includes("math-inline");
  const isLangMath = classes.includes("language-math");
  if (!isDisplay && !isInline && !isLangMath) return null;
  return { node: el, isDisplay };
}

function findDisplayMathCodeInPre(pre: HastElement): HastElement | null {
  const children = pre.children ?? [];
  const elementChildren = children.filter((c) => c.type === "element");
  if (elementChildren.length !== 1) return null;
  const match = isMathCodeElement(elementChildren[0]);
  if (!match || !match.isDisplay) return null;
  return match.node;
}

function walkChildren(parent: { children?: HastNode[] }): void {
  const children = parent.children;
  if (!Array.isArray(children) || children.length === 0) return;

  for (let i = 0; i < children.length; i += 1) {
    const child = children[i];
    if (child.type !== "element") continue;
    const el = child as HastElement;

    // Avoid double-wrapping if the plugin somehow runs twice
    if (el.properties && typeof el.properties["data-mv-key"] === "string") {
      continue;
    }

    // Case 1: Display math `<pre><code class="language-math math-display">...</code></pre>`
    if (el.tagName === "pre") {
      const displayCode = findDisplayMathCodeInPre(el);
      if (displayCode) {
        const rawTex = extractPlainText(displayCode);
        const key = computeFormulaKey(rawTex);
        if (key) {
          children[i] = {
            type: "element",
            tagName: "mv-block",
            properties: {
              "data-mv-key": key,
              ...(looksLikeVerifiableRelationTex(rawTex)
                ? { "data-mv-rel": "1" }
                : {}),
            },
            children: [el],
          };
        }
        continue;
      }
    }

    // Case 2: Inline math `<code class="language-math math-inline">...</code>`
    const inlineMatch = isMathCodeElement(el);
    if (inlineMatch) {
      const rawTex = extractPlainText(inlineMatch.node);
      const key = computeFormulaKey(rawTex);
      if (key) {
        const isBlock = inlineMatch.isDisplay;
        children[i] = {
          type: "element",
          tagName: isBlock ? "mv-block" : "mv-inline",
          properties: {
            "data-mv-key": key,
            ...(looksLikeVerifiableRelationTex(rawTex)
              ? { "data-mv-rel": "1" }
              : {}),
          },
          children: [el],
        };
      }
      continue;
    }

    walkChildren(el);
  }
}

export function rehypeMathVerify() {
  return (tree: HastRoot) => {
    walkChildren(tree);
  };
}
