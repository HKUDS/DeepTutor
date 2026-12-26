// Display math (\[…\], \(…\), $$…$$) plus single-dollar inline math ($…$).
// The inline form mirrors remark-math's "tight" rule — no space just inside the
// delimiters — so prose currency like "$5 and $10" is not swallowed, while real
// inline math ($x = [1, 5, 9]$) is protected from citation linkification.
export const MATH_SPAN_REGEX =
  /\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$\$[\s\S]*?\$\$|\$(?!\s)(?:\\.|[^$\n])*?(?<!\s)\$/g;

/**
 * Character ranges the renderer classifies as maths.
 *
 * Protected spans (inline code and fences) split the scan: a delimiter written
 * literally inside one code span must not pair with its opposite in another
 * code span and swallow prose — or a citation — sitting between them.
 */
export function mathSpanRanges(
  text: string,
  protectedRanges: ReadonlyArray<readonly [number, number]> = [],
): Array<[number, number]> {
  const blocked = protectedRanges
    .map(([from, to]) => [
      Math.max(0, Math.min(from, to)),
      Math.min(text.length, Math.max(from, to)),
    ] as [number, number])
    .filter(([from, to]) => to > from)
    .sort((a, b) => a[0] - b[0]);
  const merged: Array<[number, number]> = [];
  for (const [from, to] of blocked) {
    const last = merged[merged.length - 1];
    if (last && from <= last[1]) last[1] = Math.max(last[1], to);
    else merged.push([from, to]);
  }

  const ranges: Array<[number, number]> = [];
  const collect = (chunk: string, offset: number) => {
    const matcher = new RegExp(MATH_SPAN_REGEX.source, MATH_SPAN_REGEX.flags);
    for (const match of chunk.matchAll(matcher)) {
      if (match.index === undefined) continue;
      ranges.push([offset + match.index, offset + match.index + match[0].length]);
    }
  };

  let cursor = 0;
  for (const [from, to] of merged) {
    if (from > cursor) collect(text.slice(cursor, from), cursor);
    cursor = Math.max(cursor, to);
  }
  if (cursor < text.length) collect(text.slice(cursor), cursor);
  return ranges;
}
