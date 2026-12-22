/**
 * Count non-overlapping, case-insensitive occurrences of a complete search
 * phrase. Keeping this shared prevents PDF result counts from drifting from
 * the exact-phrase highlighting shown in the text layer.
 */
export function countPhraseOccurrences(text: string, phrase: string): number {
  const needle = phrase.trim().toLocaleLowerCase();
  if (!needle) return 0;

  const haystack = text.toLocaleLowerCase();
  let count = 0;
  let from = 0;
  while ((from = haystack.indexOf(needle, from)) !== -1) {
    count += 1;
    from += needle.length;
  }
  return count;
}
