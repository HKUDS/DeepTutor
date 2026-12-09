import { useCallback, useEffect, useRef, useState } from 'react'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { activeCaptionIndex, captionEndTime } from './caption-timing'
import type { ListeningPlayback, ListeningPlayerController } from './ListeningPlaybackControls'

type CaptionLoop = {
  cues: readonly SchemaCaptionCue[]
  controller: ListeningPlayerController
  index: number
  start: number
  end: number
}

const BACKGROUND_CHECK_MS = 100

function includesTime(loop: CaptionLoop, time: number) {
  return time >= loop.start && time < loop.end
}

export function useCaptionLoop(cues: readonly SchemaCaptionCue[], playback: ListeningPlayback | null) {
  const [selection, setSelection] = useState<CaptionLoop | null>(null)
  const expectedSeek = useRef<{ controller: ListeningPlayerController; time: number } | null>(null)
  const controller = playback?.controller
  const loop = selection?.controller === controller && selection?.cues === cues ? selection : null
  const index = playback ? activeCaptionIndex(cues, playback.time) : -1
  const cue = cues[index]
  const duration = playback?.duration || Infinity
  const end = cue ? Math.min(captionEndTime(cues, index) ?? duration, duration) : 0
  const canLoop = Boolean(cue && Number.isFinite(end) && end > cue.start_seconds && playback && playback.time < end)
  const playing = playback?.playing
  const ended = playback?.ended

  const rewind = useCallback(({ controller, start }: CaptionLoop) => {
    if (controller.currentTime() === start) return
    expectedSeek.current = { controller, time: start }
    controller.seek(start)
  }, [])

  function toggleLoop() {
    if (loop) {
      setSelection(null)
      return
    }
    if (!controller || !cue || !canLoop) return
    const next = { cues, controller, index, start: cue.start_seconds, end }
    setSelection(next)
    rewind(next)
    if (!playing) controller.play()
  }

  const seek = useCallback((time: number, options?: { exitLoop?: boolean }) => {
    expectedSeek.current = null
    setSelection(current => current && !options?.exitLoop && current.controller === controller && includesTime(current, time) ? current : null)
    controller?.seek(time)
  }, [controller])

  const onNativeSeek = useCallback((controller: ListeningPlayerController, time: number) => {
    const expected = expectedSeek.current
    expectedSeek.current = null
    if (expected?.controller === controller && Math.abs(expected.time - time) < 0.01) return
    setSelection(current => current?.controller === controller && !includesTime(current, time) ? null : current)
  }, [])

  useEffect(() => {
    if (!loop) return
    if (ended) {
      rewind(loop)
      loop.controller.play()
    }
    if (!playing) return

    let frame: number
    let waitingForSeek = false
    const checkBoundary = () => {
      const time = loop.controller.currentTime()
      if (time < loop.end) {
        waitingForSeek = false
      } else if (!waitingForSeek) {
        // The iframe may keep reporting the old position until its seek finishes.
        rewind(loop)
        waitingForSeek = loop.controller.currentTime() >= loop.end
      }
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
  }, [loop, playing, ended, rewind])

  return { loopIndex: loop?.index, canLoop, toggleLoop, seek, onNativeSeek }
}
