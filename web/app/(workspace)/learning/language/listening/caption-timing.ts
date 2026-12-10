import type { SchemaCaptionCue } from '@/contracts/generated/api'
import type { PlaybackRange } from './media'

export type CaptionRange = { firstIndex: number; lastIndex: number }
const MIN_CAPTION_GAP_SECONDS = 1.5
export const CAPTION_OFFSET_STEP_SECONDS = 0.5
export const MAX_CAPTION_OFFSET_SECONDS = 3600

function roundSeconds(value: number) {
  const rounded = Math.round(value * 1000) / 1000
  return rounded === 0 ? 0 : rounded
}

export function normalizeCaptionOffset(seconds: number) {
  if (!Number.isFinite(seconds)) return 0
  return roundSeconds(Math.max(-MAX_CAPTION_OFFSET_SECONDS, Math.min(MAX_CAPTION_OFFSET_SECONDS, seconds)))
}

export function formatCaptionOffset(seconds: number) {
  const normalized = normalizeCaptionOffset(seconds)
  const sign = normalized > 0 ? '+' : ''
  return `${sign}${normalized.toFixed(1)}s`
}

export function shiftCaptionCues<T extends SchemaCaptionCue>(cues: readonly T[], offsetSeconds: number): readonly T[] {
  const offset = normalizeCaptionOffset(offsetSeconds)
  if (offset === 0) return cues
  return cues.map(cue => {
    const start = Math.max(0, roundSeconds(cue.start_seconds + offset))
    const end = cue.end_seconds === undefined || cue.end_seconds === null
      ? cue.end_seconds
      : Math.max(0, roundSeconds(cue.end_seconds + offset))
    return { ...cue, start_seconds: start, end_seconds: end }
  })
}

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

export function nearestCaptionIndex(cues: readonly SchemaCaptionCue[], time: number, loopIndex?: number) {
  if (loopIndex !== undefined && cues[loopIndex]) return loopIndex
  const active = activeCaptionIndex(cues, time)
  if (active >= 0) return active
  for (let index = cues.length - 1; index >= 0; index -= 1) {
    if (cues[index].start_seconds <= time) return index
  }
  return -1
}

export function stepPlaybackRate(rates: readonly number[], currentRate: number, direction: -1 | 1): number | undefined {
  if (rates.length < 2) return undefined
  const sorted = [...rates].sort((a, b) => a - b)
  const exactIndex = sorted.findIndex(rate => Math.abs(rate - currentRate) < 0.001)
  if (exactIndex >= 0) {
    return sorted[exactIndex + direction]
  }
  if (direction > 0) {
    return sorted.find(rate => rate > currentRate)
  }
  for (let index = sorted.length - 1; index >= 0; index -= 1) {
    if (sorted[index] < currentRate) return sorted[index]
  }
  return undefined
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
