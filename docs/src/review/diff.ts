export interface ReviewBlock {
  id: string;
  section: string;
  title: string;
  kind: string;
  text: string;
  signature?: string;
  links?: string[];
}

export type ReviewChange =
  | { type: "added"; current: ReviewBlock }
  | { type: "modified"; current: ReviewBlock; previous: ReviewBlock }
  | { type: "deleted"; previous: ReviewBlock };

type Match = [number, number];

// Keep long tables and code listings from allocating unbounded comparison matrices.
const MAX_COMPARISONS = 300_000;

function matchingPositions(before: string[], after: string[]): Match[] {
  const result: Match[] = [];
  let start = 0;
  let beforeEnd = before.length;
  let afterEnd = after.length;
  while (start < beforeEnd && start < afterEnd && before[start] === after[start]) {
    result.push([start, start]);
    start++;
  }
  while (start < beforeEnd && start < afterEnd && before[beforeEnd - 1] === after[afterEnd - 1]) {
    beforeEnd--;
    afterEnd--;
  }

  const width = afterEnd - start + 1;
  const height = beforeEnd - start + 1;
  if (width * height <= MAX_COMPARISONS) {
    const table = new Uint32Array(width * height);
    for (let row = height - 2; row >= 0; row--) {
      for (let column = width - 2; column >= 0; column--) {
        const index = row * width + column;
        table[index] = before[start + row] === after[start + column]
          ? table[index + width + 1] + 1
          : Math.max(table[index + width], table[index + 1]);
      }
    }
    let row = 0;
    let column = 0;
    while (row < height - 1 && column < width - 1) {
      if (before[start + row] === after[start + column]) {
        result.push([start + row, start + column]);
        row++;
        column++;
      } else if (table[(row + 1) * width + column] >= table[row * width + column + 1]) {
        row++;
      } else {
        column++;
      }
    }
  }

  while (beforeEnd < before.length) {
    result.push([beforeEnd++, afterEnd++]);
  }
  return result;
}

function blockContent(block: ReviewBlock): string {
  return JSON.stringify([block.kind, block.text, block.signature, block.links]);
}

export function changedBlocks(before: ReviewBlock[], after: ReviewBlock[]): ReviewChange[] {
  const changes: ReviewChange[] = [];
  const matches = matchingPositions(before.map(blockContent), after.map(blockContent));
  matches.push([before.length, after.length]);
  let beforeStart = 0;
  let afterStart = 0;
  for (const [beforeEnd, afterEnd] of matches) {
    const old = before.slice(beforeStart, beforeEnd);
    const latest = after.slice(afterStart, afterEnd);
    let oldIndex = 0;
    let latestIndex = 0;
    // Pair same-kind blocks within a change hunk and the same section.
    const scope = (block: ReviewBlock) => JSON.stringify([block.section, block.kind]);
    const pairs = matchingPositions(old.map(scope), latest.map(scope));
    pairs.push([old.length, latest.length]);
    for (const [oldStop, latestStop] of pairs) {
      while (oldIndex < oldStop) changes.push({ type: "deleted", previous: old[oldIndex++] });
      while (latestIndex < latestStop) changes.push({ type: "added", current: latest[latestIndex++] });
      if (oldStop < old.length) {
        changes.push({ type: "modified", previous: old[oldIndex++], current: latest[latestIndex++] });
      }
    }
    beforeStart = beforeEnd + 1;
    afterStart = afterEnd + 1;
  }
  return changes;
}

type InlineChange = { type: "equal" | "added" | "deleted"; text: string };

export function changedWords(before: string, after: string, locale: string): InlineChange[] {
  const segmenter = new Intl.Segmenter(locale, { granularity: "word" });
  const tokenize = (value: string) => Array.from(segmenter.segment(value), (part) => part.segment);
  const oldWords = tokenize(before);
  const latestWords = tokenize(after);
  const matches = matchingPositions(oldWords, latestWords);
  matches.push([oldWords.length, latestWords.length]);
  const result: InlineChange[] = [];
  let oldStart = 0;
  let latestStart = 0;
  for (const [oldEnd, latestEnd] of matches) {
    if (oldStart < oldEnd) {
      result.push({ type: "deleted", text: oldWords.slice(oldStart, oldEnd).join("") });
    }
    if (latestStart < latestEnd) {
      result.push({ type: "added", text: latestWords.slice(latestStart, latestEnd).join("") });
    }
    if (latestEnd < latestWords.length) {
      const word = latestWords[latestEnd];
      const last = result.at(-1);
      if (last?.type === "equal") last.text += word;
      else result.push({ type: "equal", text: word });
    }
    oldStart = oldEnd + 1;
    latestStart = latestEnd + 1;
  }
  return result;
}
