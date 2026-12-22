import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { activeCaptionIndex, captionEndTime, captionGapAt, captionGaps, captionRangeTimes, type CaptionRange } from './caption-timing'
import type { ListeningPlayback, ListeningPlayerController } from './ListeningPlaybackControls'
import type { PlaybackRange } from './media'

type ListeningLoop = PlaybackRange & {
  controller: ListeningPlayerController
  cues: readonly SchemaCaptionCue[]
} & ({ kind: 'caption'; index: number } | ({ kind: 'range' } & CaptionRange))

const BACKGROUND_CHECK_MS = 100
const MIN_REMAINING_GAP_SECONDS = 0.25
const ASYNC_SEEK_SETTLE_MS = 500

function includesTime(loop: PlaybackRange, time: number) {
  return time >= loop.start && time < loop.end
}

export function useListeningLoop(cues: readonly SchemaCaptionCue[], playback: ListeningPlayback | null, suspended = false) {
  const [selection, setSelection] = useState<ListeningLoop | null>(null)
  const [skipGaps, setSkipGaps] = useState(false)
  const expectedSeek = useRef<{ controller: ListeningPlayerController; time: number } | null>(null)
  const deferGapCheck = useRef(0)
  const controller = playback?.controller
  const loop = selection && selection.controller === controller && selection.cues === cues ? selection : null
  const index = playback ? activeCaptionIndex(cues, playback.time) : -1
  const cue = cues[index]
  const duration = playback?.duration || Infinity
  const gaps = useMemo(() => captionGaps(cues), [cues])
  const canSkipGaps = Boolean(controller && gaps[0] && gaps[0].end < duration)
  const end = cue ? Math.min(captionEndTime(cues, index) ?? duration, duration) : 0
  const canLoop = Boolean(cue && Number.isFinite(end) && end > cue.start_seconds && playback && playback.time < end)
  const playing = playback?.playing
  const ended = playback?.ended

  function toggleSkipGaps() {
    if (canSkipGaps) setSkipGaps(enabled => !enabled)
  }

  const rewind = useCallback(({ controller, start }: ListeningLoop) => {
    if (controller.currentTime() === start) return
    expectedSeek.current = { controller, time: start }
    controller.seek(start)
  }, [])

  function startLoop(next: ListeningLoop) {
    setSelection(next)
    rewind(next)
    if (!playing) next.controller.play()
  }

  function toggleLoop() {
    if (loop?.kind === 'caption') {
      setSelection(null)
      return
    }
    if (!controller || !cue || !canLoop) return
    startLoop({ kind: 'caption', cues, controller, index, start: cue.start_seconds, end })
  }

  function startRangeLoop(range: CaptionRange) {
    if (!playback) return
    const times = captionRangeTimes(cues, range, playback.duration)
    if (times) startLoop({ kind: 'range', controller: playback.controller, cues, ...range, ...times })
  }

  function stopRangeLoop() {
    setSelection(current => current?.kind === 'range' ? null : current)
  }

  const seek = useCallback((time: number, options?: { exitCaptionLoop?: boolean }) => {
    expectedSeek.current = null
    setSelection(current => current && current.controller === controller && includesTime(current, time) &&
      (current.kind === 'range' || !options?.exitCaptionLoop) ? current : null)
    if (!controller) return
    controller.seek(time)
    // Let an asynchronous iframe seek land before automatic skipping can intervene.
    deferGapCheck.current = Math.abs(controller.currentTime() - time) < 0.01 ? 0 : performance.now() + ASYNC_SEEK_SETTLE_MS
  }, [controller])

  const onNativeSeek = useCallback((controller: ListeningPlayerController, time: number) => {
    const expected = expectedSeek.current
    expectedSeek.current = null
    if (expected?.controller === controller && Math.abs(expected.time - time) < 0.01) return
    setSelection(current => current?.controller === controller && !includesTime(current, time) ? null : current)
  }, [])

  useEffect(() => {
    if (suspended || !controller || (!loop && !(skipGaps && canSkipGaps))) return
    if (loop && ended) {
      rewind(loop)
      controller.play()
    }
    if (!playing) return

    let frame: number
    let waitingForSeek = false
    let skippedGap: PlaybackRange | undefined
    const checkBoundary = () => {
      const time = controller.currentTime()
      if (loop && time >= loop.end) {
        skippedGap = undefined
        if (!waitingForSeek) {
          // The iframe may keep reporting the old position until its seek finishes.
          rewind(loop)
          waitingForSeek = controller.currentTime() >= loop.end
        }
        return
      }
      waitingForSeek = false

      if (!skipGaps || !canSkipGaps || loop?.kind === 'caption' || (loop && time < loop.start) || performance.now() < deferGapCheck.current) return
      const gap = captionGapAt(gaps, time)
      if (!gap) {
        skippedGap = undefined
        return
      }
      if (gap === skippedGap || gap.end >= (loop?.end ?? duration) || gap.end - time < MIN_REMAINING_GAP_SECONDS) return
      skippedGap = gap
      controller.seek(gap.end)
    }
    const draw = () => {
      checkBoundary()
      frame = window.requestAnimationFrame(draw)
    }
    frame = window.requestAnimationFrame(draw)
    // Animation frames pause in background tabs, but audio can continue playing.
    const timer = window.setInterval(() => { if (document.hidden) checkBoundary() }, BACKGROUND_CHECK_MS)
    return () => {
      window.cancelAnimationFrame(frame)
      window.clearInterval(timer)
    }
  }, [suspended, canSkipGaps, controller, duration, ended, gaps, loop, playing, rewind, skipGaps])

  return {
    loopIndex: loop?.kind === 'caption' ? loop.index : undefined,
    rangeLoop: loop?.kind === 'range' ? loop : null,
    canLoop, toggleLoop, startRangeLoop, stopRangeLoop, seek, onNativeSeek, skipGaps, canSkipGaps, toggleSkipGaps,
  }
}
