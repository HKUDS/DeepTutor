import type { SchemaCaptionCue } from '@/contracts/generated/api'

export function captionEndTime(cues: readonly SchemaCaptionCue[], index: number) {
  return cues[index].end_seconds ?? cues[index + 1]?.start_seconds
}

export function activeCaptionIndex(cues: readonly SchemaCaptionCue[], time: number) {
  for (let index = cues.length - 1; index >= 0; index -= 1) {
    const cue = cues[index]
    const end = captionEndTime(cues, index) ?? Infinity
    if (cue.start_seconds <= time && time < end) return index
  }
  return -1
}
