export type WritingRange = { start: number; end: number }

export function templateSlots(text: string): WritingRange[] {
  return Array.from(text.matchAll(/\[[^\[\]\n]+\]/gu), match => ({
    start: match.index, end: match.index + match[0].length,
  }))
}

export function remapUnchangedRanges(before: string, after: string, ranges: WritingRange[]): WritingRange[] {
  if (before === after) return ranges
  const delta = after.length - before.length
  let left = 0
  while (left < before.length && left < after.length && before[left] === after[left]) left++
  let right = before.length
  while (right > left && right + delta > left && before[right - 1] === after[right + delta - 1]) right--
  return ranges.flatMap(range => {
    if (range.end <= left) return [range]
    if (range.start >= right) return [{ start: range.start + delta, end: range.end + delta }]
    return []
  })
}

export function locateEvaluationQuote(original: string, draft: string, quote: string): WritingRange | undefined {
  if (!quote) return
  const start = original.indexOf(quote)
  if (start < 0 || original.indexOf(quote, start + 1) >= 0) return
  const [mapped] = remapUnchangedRanges(original, draft, [{ start, end: start + quote.length }])
  if (mapped && draft.slice(mapped.start, mapped.end) === quote) return mapped
  const current = draft.indexOf(quote)
  if (current >= 0 && draft.indexOf(quote, current + 1) < 0) {
    return { start: current, end: current + quote.length }
  }
}
