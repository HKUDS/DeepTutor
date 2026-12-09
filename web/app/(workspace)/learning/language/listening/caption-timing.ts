import type { SchemaCaptionCue } from '@/contracts/generated/api'
import type { PlaybackRange } from './media'

export type CaptionRange = { firstIndex: number; lastIndex: number }
const MIN_CAPTION_GAP_SECONDS = 1.5

export function captionEndTime(cues: readonly SchemaCaptionCue[], index: number) {
  return cues[index].end_seconds ?? cues[index + 1]?.start_seconds
}

export function captionGaps(cues: readonly SchemaCaptionCue[]) {
  const gaps: PlaybackRange[] = []
  let coveredUntil = 0
  for (const [index, cue] of cues.entries()) {
    if (!Number.isFinite(cue.start_seconds) || cue.start_seconds < 0) continue
    if (cue.start_seconds - coveredUntil >= MIN_CAPTION_GAP_SECONDS) {
      gaps.push({ start: coveredUntil, end: cue.start_seconds })
    }
    coveredUntil = Math.max(coveredUntil, cue.start_seconds, captionEndTime(cues, index) ?? Infinity)
  }
  return gaps
}

export function captionGapAt(gaps: readonly PlaybackRange[], time: number) {
  let low = 0
  let high = gaps.length - 1
  while (low <= high) {
    const index = Math.floor((low + high) / 2)
    const gap = gaps[index]
    if (time < gap.start) high = index - 1
    else if (time >= gap.end) low = index + 1
    else return gap
  }
  return undefined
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
