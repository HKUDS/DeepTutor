/**
 * CoCo: a fill-in-the-blank question is answered blank by blank, and only the
 * final results are graded (deeptutor/coco/grading.py). The number of blanks
 * comes from the reference answer, split exactly as the backend splits it.
 */

export const BLANK_SEPARATOR = "；";

const SPLIT = /[;\n]/;
const ENUMERATOR = /^\s*(?:\(\d+\)|\d+、|\d+\.(?!\d))\s*/;
const EDGE_PUNCTUATION = /^[\s.。,，:：!！?？、]+|[\s.。,，:：!！?？、]+$/g;

/** Full-width ASCII (０-９, ；, （ ...) to half-width, like the backend. */
function halfWidth(text: string): string {
  return text.replace(/[！-～]/g, (char) =>
    String.fromCharCode(char.charCodeAt(0) - 0xfee0),
  );
}

export function blankCount(reference: string | null | undefined): number {
  const parts = halfWidth(reference ?? "")
    .split(SPLIT)
    .map((part) => part.replace(ENUMERATOR, "").replace(EDGE_PUNCTUATION, ""))
    .filter(Boolean);
  return Math.max(parts.length, 1);
}

/** One box's text, kept free of the separators the answer is joined with. */
function clean(value: string): string {
  return value.replace(/[;；\n]/g, " ");
}

export function splitBlanks(answer: string, count: number): string[] {
  const parts = answer ? answer.split(BLANK_SEPARATOR) : [];
  return Array.from({ length: count }, (_, index) => parts[index] ?? "");
}

export function joinBlanks(values: readonly string[]): string {
  return values.map(clean).join(BLANK_SEPARATOR);
}

export function blanksFilled(answer: string, count: number): boolean {
  return splitBlanks(answer, count).every((value) => value.trim() !== "");
}
