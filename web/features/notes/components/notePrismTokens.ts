/**
 * Maps Prism/refractor token trees to inline styles, so notes code blocks can
 * be painted with the exact same colours the chat renderer uses.
 *
 * `createStyleObject` mirrors `react-syntax-highlighter/dist/esm/create-element`
 * (including its selector-permutation behaviour) so that a token stack resolves
 * to byte-identical inline styles; `collectTokenSpans` flattens a refractor
 * hast tree into contiguous `[from, to)` ranges relative to the source text.
 */

export type PrismStyleValue = string | number;

export type PrismStylesheet = Record<
  string,
  Record<string, PrismStyleValue> | undefined
>;

export type TokenStyle = Record<string, PrismStyleValue>;

export type HastText = { type: "text"; value: string };

export type HastElement = {
  type: "element";
  properties?: { className?: unknown } | null;
  children?: HastNode[] | null;
};

export type HastNode = HastText | HastElement;

export type TokenSpan = {
  /** Offset of the first character, relative to the tokenised source. */
  from: number;
  /** Offset one past the last character. */
  to: number;
  style: TokenStyle;
};

// Every permutation of the power set of class names, mirroring
// react-syntax-highlighter's own implementation (including its 4-name cap) so
// selector merge order stays identical.
function powerSetPermutations(classNames: string[]): string[] {
  const length = classNames.length;
  if (length === 0 || length === 1) return classNames;
  if (length === 2) {
    return [
      classNames[0],
      classNames[1],
      `${classNames[0]}.${classNames[1]}`,
      `${classNames[1]}.${classNames[0]}`,
    ];
  }
  if (length === 3) {
    return [
      classNames[0],
      classNames[1],
      classNames[2],
      `${classNames[0]}.${classNames[1]}`,
      `${classNames[0]}.${classNames[2]}`,
      `${classNames[1]}.${classNames[0]}`,
      `${classNames[1]}.${classNames[2]}`,
      `${classNames[2]}.${classNames[0]}`,
      `${classNames[2]}.${classNames[1]}`,
      `${classNames[0]}.${classNames[1]}.${classNames[2]}`,
      `${classNames[0]}.${classNames[2]}.${classNames[1]}`,
      `${classNames[1]}.${classNames[0]}.${classNames[2]}`,
      `${classNames[1]}.${classNames[2]}.${classNames[0]}`,
      `${classNames[2]}.${classNames[0]}.${classNames[1]}`,
      `${classNames[2]}.${classNames[1]}.${classNames[0]}`,
    ];
  }
  const [a, b, c, d] = classNames;
  return [
    a,
    b,
    c,
    d,
    `${a}.${b}`,
    `${a}.${c}`,
    `${a}.${d}`,
    `${b}.${a}`,
    `${b}.${c}`,
    `${b}.${d}`,
    `${c}.${a}`,
    `${c}.${b}`,
    `${c}.${d}`,
    `${d}.${a}`,
    `${d}.${b}`,
    `${d}.${c}`,
    `${a}.${b}.${c}`,
    `${a}.${b}.${d}`,
    `${a}.${c}.${b}`,
    `${a}.${c}.${d}`,
    `${a}.${d}.${b}`,
    `${a}.${d}.${c}`,
    `${b}.${a}.${c}`,
    `${b}.${a}.${d}`,
    `${b}.${c}.${a}`,
    `${b}.${c}.${d}`,
    `${b}.${d}.${a}`,
    `${b}.${d}.${c}`,
    `${c}.${a}.${b}`,
    `${c}.${a}.${d}`,
    `${c}.${b}.${a}`,
    `${c}.${b}.${d}`,
    `${c}.${d}.${a}`,
    `${c}.${d}.${b}`,
    `${d}.${a}.${b}`,
    `${d}.${a}.${c}`,
    `${d}.${b}.${a}`,
    `${d}.${b}.${c}`,
    `${d}.${c}.${a}`,
    `${d}.${c}.${b}`,
    `${a}.${b}.${c}.${d}`,
    `${a}.${b}.${d}.${c}`,
    `${a}.${c}.${b}.${d}`,
    `${a}.${c}.${d}.${b}`,
    `${a}.${d}.${b}.${c}`,
    `${a}.${d}.${c}.${b}`,
    `${b}.${a}.${c}.${d}`,
    `${b}.${a}.${d}.${c}`,
    `${b}.${c}.${a}.${d}`,
    `${b}.${c}.${d}.${a}`,
    `${b}.${d}.${a}.${c}`,
    `${b}.${d}.${c}.${a}`,
    `${c}.${a}.${b}.${d}`,
    `${c}.${a}.${d}.${b}`,
    `${c}.${b}.${a}.${d}`,
    `${c}.${b}.${d}.${a}`,
    `${c}.${d}.${a}.${b}`,
    `${c}.${d}.${b}.${a}`,
    `${d}.${a}.${b}.${c}`,
    `${d}.${a}.${c}.${b}`,
    `${d}.${b}.${a}.${c}`,
    `${d}.${b}.${c}.${a}`,
    `${d}.${c}.${a}.${b}`,
    `${d}.${c}.${b}.${a}`,
  ];
}

const combinationCache = new Map<string, string[]>();

function classNameCombinations(classNames: string[]): string[] {
  if (classNames.length <= 1) return classNames;
  const key = classNames.join(".");
  const cached = combinationCache.get(key);
  if (cached) return cached;
  const computed = powerSetPermutations(classNames);
  combinationCache.set(key, computed);
  return computed;
}

/**
 * Resolve the inline style for one token, given the class names Prism assigned
 * to it (e.g. `["token", "keyword", "control"]`).
 */
export function createStyleObject(
  classNames: readonly string[],
  stylesheet: PrismStylesheet,
  elementStyle: TokenStyle = {},
): TokenStyle {
  const tokenClassNames = classNames.filter((name) => name !== "token");
  return classNameCombinations(tokenClassNames).reduce<TokenStyle>(
    (style, className) => Object.assign({}, style, stylesheet[className]),
    { ...elementStyle },
  );
}

function classNamesOf(node: HastElement): string[] {
  const raw = node.properties?.className;
  if (Array.isArray(raw)) {
    return raw.filter((value): value is string => typeof value === "string");
  }
  if (typeof raw === "string") {
    return raw.trim().split(/\s+/).filter(Boolean);
  }
  return [];
}

/**
 * Flatten a refractor hast tree into contiguous `[from, to)` spans carrying the
 * inline style of the deepest token that covers them.
 *
 * Class names accumulate down the tree (BlockNote/refractor tokens nest), and a
 * leaf's accumulated names are de-duplicated, matching how
 * react-syntax-highlighter resolves styles per rendered span.
 */
export function collectTokenSpans(
  nodes: readonly HastNode[],
  stylesheet: PrismStylesheet,
  offset = 0,
): TokenSpan[] {
  const spans: TokenSpan[] = [];

  const walk = (list: readonly HastNode[], classNames: string[], from: number): number => {
    let cursor = from;
    for (const node of list) {
      if (node.type === "text") {
        const to = cursor + node.value.length;
        const style = createStyleObject(Array.from(new Set(classNames)), stylesheet);
        if (to > cursor && Object.keys(style).length > 0) {
          spans.push({ from: cursor, to, style });
        }
        cursor = to;
        continue;
      }
      cursor = walk(
        node.children ?? [],
        classNames.concat(classNamesOf(node)),
        cursor,
      );
    }
    return cursor;
  };

  walk(nodes, [], offset);
  return spans;
}

/** Base colour of a theme (the `code` rule chat applies to the block). */
export function themeForeground(stylesheet: PrismStylesheet): string | undefined {
  for (const selector of ['code[class*="language-"]', 'pre[class*="language-"]']) {
    const color = stylesheet[selector]?.color;
    if (typeof color === "string") return color;
  }
  return undefined;
}

/** Base background of a theme (the `pre` rule chat applies to the block). */
export function themeBackground(stylesheet: PrismStylesheet): string | undefined {
  const pre = stylesheet['pre[class*="language-"]'];
  if (!pre) return undefined;
  if (typeof pre.backgroundColor === "string") return pre.backgroundColor;
  if (typeof pre.background === "string") return pre.background;
  return undefined;
}
