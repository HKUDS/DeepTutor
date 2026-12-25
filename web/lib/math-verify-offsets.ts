import { mapMarkdownProse } from "./markdown-fences";
import { computeFormulaKey } from "./math-verify-key";
import { parseModelThinkingSegments } from "./think-segments";

export type FormulaOffsets = ReadonlyMap<string, readonly number[]>;

// Match the backend's explicit math delimiters. Code examples and trace
// segments do not consume occurrences in the visible answer.
const spans =
  /(?<!\\)\$\$([\s\S]+?)(?<!\\)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<![\\$])\$(?![\s$])((?:\\.|[^$\\\n])+?)(?<![\s\\])\$(?!\$)/g;

/** Take a snapshot for this block before advancing the local document cursor. */
export function takeFormulaOffsets(
  content: string,
  counts: Map<string, number>,
): FormulaOffsets {
  const offsets = new Map<string, number[]>();
  const prose = mapMarkdownProse(
    content,
    (text) => text.replace(/(`+)[^\n]*?\1/g, " "),
    () => "",
  );
  for (const match of prose.matchAll(spans)) {
    const key = computeFormulaKey(match[1] ?? match[2] ?? match[3] ?? match[4]);
    const count = counts.get(key) ?? 0;
    const positions = offsets.get(key);
    if (positions) positions.push(count);
    else offsets.set(key, [count]);
    counts.set(key, count + 1);
  }
  return offsets;
}

/** Count in source order even when the process fold mounts after the answer. */
export function segmentFormulaOffsets(
  segments: readonly { kind: string; key: string; text?: string }[],
): ReadonlyMap<string, FormulaOffsets> {
  const counts = new Map<string, number>();
  const offsets = new Map<string, FormulaOffsets>();
  for (const segment of segments) {
    if (segment.kind !== "text" || !segment.text) continue;
    const prose = parseModelThinkingSegments(segment.text)
      .filter((part) => part.kind === "text")
      .map((part) => part.content)
      .join("\n");
    offsets.set(segment.key, takeFormulaOffsets(prose, counts));
  }
  return offsets;
}
