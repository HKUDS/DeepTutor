import type { WritingMark, WritingMarkColor } from './api'
import { locateEvaluationQuote, remapUnchangedRanges, type WritingRange } from './writing-ranges'

export const markColors = [
  { color: 'yellow', label: 'languageWriting.markYellow', fill: 'bg-amber-300/40 dark:bg-amber-300/25', dot: 'bg-amber-300' },
  { color: 'purple', label: 'languageWriting.markPurple', fill: 'bg-violet-300/40 dark:bg-violet-300/25', dot: 'bg-violet-300' },
  { color: 'green', label: 'languageWriting.markGreen', fill: 'bg-emerald-300/40 dark:bg-emerald-300/25', dot: 'bg-emerald-300' },
] as const

export function markColor(color: WritingMarkColor) {
  return markColors.find(item => item.color === color) ?? markColors[0]
}

export function locateWritingMark(mark: WritingMark, draft: string): WritingRange | undefined {
  const [mapped] = remapUnchangedRanges(mark.draft_text, draft, [{ start: mark.start, end: mark.end }])
  if (mapped && draft.slice(mapped.start, mapped.end) === mark.quote) return mapped
  return locateEvaluationQuote(mark.draft_text, draft, mark.quote)
}

export type LocatedWritingMark = WritingMark & { range?: WritingRange }

export function writingMarkSpans(marks: LocatedWritingMark[]) {
  const boundaries = new Map<number, { starting: LocatedWritingMark[]; ending: LocatedWritingMark[] }>()
  for (const mark of marks) {
    if (!mark.range) continue
    const { start, end } = mark.range
    const from = boundaries.get(start) ?? { starting: [], ending: [] }
    const to = boundaries.get(end) ?? { starting: [], ending: [] }
    from.starting.push(mark)
    to.ending.push(mark)
    boundaries.set(start, from)
    boundaries.set(end, to)
  }
  const active = new Set<LocatedWritingMark>()
  const result: { start: number; end: number; mark: LocatedWritingMark }[] = []
  let previous = 0
  for (const [offset, boundary] of [...boundaries.entries()].sort(([left], [right]) => left - right)) {
    const mark = active.values().next().value
    if (mark) result.push({ start: previous, end: offset, mark })
    for (const ended of boundary.ending) active.delete(ended)
    for (const started of boundary.starting) active.add(started)
    previous = offset
  }
  return result
}
