import type { SchemaCaptionCue } from '@/contracts/generated/api'

export type CaptionRange = { firstIndex: number; lastIndex: number }

export function captionEndTime(cues: readonly SchemaCaptionCue[], index: number) {
  return cues[index].end_seconds ?? cues[index + 1]?.start_seconds
}

export function captionRangeTimes(cues: readonly SchemaCaptionCue[], { firstIndex, lastIndex }: CaptionRange, duration: number) {
  const first = cues[firstIndex]
  const last = cues[lastIndex]
  if (!first || !last || firstIndex > lastIndex || !Number.isFinite(first.start_seconds) || first.start_seconds < 0) return null

  const limit = duration || Infinity
  const end = Math.min(captionEndTime(cues, lastIndex) ?? limit, limit)
  if (!Number.isFinite(end) || !(end > last.start_seconds)) return null
  return { start: first.start_seconds, end }
}

export function activeCaptionIndex(cues: readonly SchemaCaptionCue[], time: number) {
  for (let index = cues.length - 1; index >= 0; index -= 1) {
    const cue = cues[index]
    const end = captionEndTime(cues, index) ?? Infinity
    if (cue.start_seconds <= time && time < end) return index
  }
  return -1
}

export function adjacentCaptionStarts(cues: readonly SchemaCaptionCue[], time: number, duration: number, loopIndex?: number) {
  const current = cues[loopIndex ?? activeCaptionIndex(cues, time)]
  const position = current?.start_seconds ?? time
  const limit = duration || Infinity
  let previous: number | undefined
  let next: number | undefined

  for (const { start_seconds: start } of cues) {
    if (start >= limit) break
    if (start < position) previous = start
    if (start > position) {
      next = start
      break
    }
  }
  return { previous, next }
}
