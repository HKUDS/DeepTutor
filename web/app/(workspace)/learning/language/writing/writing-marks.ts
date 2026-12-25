import type { WritingMark, WritingMarkColor } from './api'
import { locateEvaluationQuote, remapUnchangedRanges, type WritingRange } from './writing-ranges'

export const markColors = [
  { color: 'yellow', label: 'languageWriting.markYellow', pigment: '#fcd34d', dot: 'bg-amber-300' },
  { color: 'purple', label: 'languageWriting.markPurple', pigment: '#c4b5fd', dot: 'bg-violet-300' },
  { color: 'green', label: 'languageWriting.markGreen', pigment: '#6ee7b7', dot: 'bg-emerald-300' },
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

export function writingMarkBackground(marks: readonly LocatedWritingMark[]): string {
  // Composite each distinct pigment once, in a consistent order. A pending mark
  // takes precedence over an addressed mark of the same color.
  return markColors.flatMap(({ color, pigment }) => {
    const matching = marks.filter(mark => mark.color === color)
    if (!matching.length) return []
    const opacity = matching.every(mark => mark.addressed)
      ? 'var(--mark-addressed-opacity)' : 'var(--mark-opacity)'
    const tint = `color-mix(in srgb, ${pigment} ${opacity}, transparent)`
    return `linear-gradient(${tint}, ${tint})`
  }).join(', ')
}

export function writingMarkSpans(marks: LocatedWritingMark[]) {
  const boundaries = new Map<number, { starting: LocatedWritingMark[]; ending: LocatedWritingMark[] }>()
  for (const mark of marks) {
    if (!mark.range || mark.range.start >= mark.range.end) continue
    const { start, end } = mark.range
    const from = boundaries.get(start) ?? { starting: [], ending: [] }
    const to = boundaries.get(end) ?? { starting: [], ending: [] }
    from.starting.push(mark)
    to.ending.push(mark)
    boundaries.set(start, from)
    boundaries.set(end, to)
  }
  const active = new Set<LocatedWritingMark>()
  const result: { start: number; end: number; marks: LocatedWritingMark[] }[] = []
  let previous = 0
  for (const [offset, boundary] of [...boundaries.entries()].sort(([left], [right]) => left - right)) {
    if (active.size) result.push({ start: previous, end: offset, marks: [...active] })
    for (const ended of boundary.ending) active.delete(ended)
    for (const started of boundary.starting) active.add(started)
    previous = offset
  }
  return result
}
