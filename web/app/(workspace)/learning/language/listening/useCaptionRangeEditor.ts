'use client'

import { useCallback, useId, useRef, useState } from 'react'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import type { CaptionRangeDraft, CaptionRangeEndpoint } from './CaptionRangeEditor'
import type { ListeningPlayback } from './ListeningPlaybackControls'
import { captionRangeTimes, type CaptionRange } from './caption-timing'

export function useCaptionRangeEditor({
  captionRows,
  playback,
  rangeLoop,
  startRangeLoop,
  stopRangeLoop,
  onBeforeOpen,
}: {
  captionRows: readonly SchemaCaptionCue[]
  playback: ListeningPlayback | null
  rangeLoop: CaptionRange | null
  startRangeLoop: (range: CaptionRange) => void
  stopRangeLoop: () => void
  onBeforeOpen?: () => void
}) {
  const rangeTriggerRef = useRef<HTMLButtonElement>(null)
  const rangeEditorId = useId()
  const [rangeDraft, setRangeDraft] = useState<CaptionRangeDraft | null>(null)

  const rangeEditor = playback && rangeDraft?.cues === captionRows ? rangeDraft : null
  const showRangeBar = Boolean(playback && (rangeEditor || rangeLoop))
  const duration = playback?.duration ?? 0

  const clearRangeDraft = useCallback(() => {
    setRangeDraft(null)
  }, [])

  const closeRangeEditor = useCallback(() => {
    setRangeDraft(null)
    rangeTriggerRef.current?.focus()
  }, [])

  const toggleRangeEditor = useCallback(() => {
    if (rangeEditor) {
      setRangeDraft(null)
      return
    }
    onBeforeOpen?.()
    setRangeDraft({
      cues: captionRows,
      firstIndex: rangeLoop?.firstIndex ?? null,
      lastIndex: rangeLoop?.lastIndex ?? null,
      picking: 'start',
    })
  }, [captionRows, onBeforeOpen, rangeEditor, rangeLoop])

  const selectRangeCaption = useCallback((index: number) => {
    if (!rangeEditor || rangeEditor.cues !== captionRows) return
    if (rangeEditor.picking === 'start') {
      if (rangeEditor.singleEndpoint && rangeEditor.lastIndex !== null) {
        const nextRange = {
          firstIndex: Math.min(index, rangeEditor.lastIndex),
          lastIndex: Math.max(index, rangeEditor.lastIndex),
        }
        if (!captionRangeTimes(captionRows, nextRange, duration)) return
        startRangeLoop(nextRange)
        setRangeDraft(null)
        return
      }
      setRangeDraft({ ...rangeEditor, firstIndex: index, lastIndex: null, picking: 'end' })
      return
    }
    if (rangeEditor.firstIndex === null) return
    const nextRange = {
      firstIndex: Math.min(rangeEditor.firstIndex, index),
      lastIndex: Math.max(rangeEditor.firstIndex, index),
    }
    if (!captionRangeTimes(captionRows, nextRange, duration)) return
    startRangeLoop(nextRange)
    setRangeDraft(null)
  }, [captionRows, duration, rangeEditor, startRangeLoop])

  const setRangeEndpointByShortcut = useCallback((endpoint: CaptionRangeEndpoint, index: number) => {
    if (!playback || !captionRows[index]) return
    onBeforeOpen?.()
    const existingFirst = rangeEditor ? rangeEditor.firstIndex : (rangeLoop?.firstIndex ?? null)
    const existingLast = rangeEditor ? rangeEditor.lastIndex : (rangeLoop?.lastIndex ?? null)

    if (endpoint === 'start') {
      if (existingLast !== null) {
        const nextRange = {
          firstIndex: Math.min(index, existingLast),
          lastIndex: Math.max(index, existingLast),
        }
        if (captionRangeTimes(captionRows, nextRange, duration)) {
          startRangeLoop(nextRange)
          setRangeDraft(null)
          return
        }
      }
      setRangeDraft({
        cues: captionRows,
        firstIndex: index,
        lastIndex: null,
        picking: 'end',
      })
      return
    }

    if (existingFirst !== null) {
      const nextRange = {
        firstIndex: Math.min(existingFirst, index),
        lastIndex: Math.max(existingFirst, index),
      }
      if (captionRangeTimes(captionRows, nextRange, duration)) {
        startRangeLoop(nextRange)
        setRangeDraft(null)
        return
      }
    }
    setRangeDraft({
      cues: captionRows,
      firstIndex: null,
      lastIndex: index,
      picking: 'start',
      singleEndpoint: true,
    })
  }, [captionRows, duration, onBeforeOpen, playback, rangeEditor, rangeLoop, startRangeLoop])

  const cancelRangeByShortcut = useCallback(() => {
    if (rangeEditor) {
      setRangeDraft(null)
      return
    }
    if (rangeLoop) {
      stopRangeLoop()
    }
  }, [rangeEditor, rangeLoop, stopRangeLoop])

  const chooseRangeEndpoint = useCallback((endpoint: CaptionRangeEndpoint) => {
    onBeforeOpen?.()
    if (rangeEditor) {
      setRangeDraft({ ...rangeEditor, picking: endpoint })
    } else if (rangeLoop) {
      setRangeDraft({
        cues: captionRows,
        firstIndex: rangeLoop.firstIndex,
        lastIndex: rangeLoop.lastIndex,
        picking: endpoint,
        singleEndpoint: true,
      })
    }
  }, [captionRows, onBeforeOpen, rangeEditor, rangeLoop])

  const stopRange = useCallback(() => {
    stopRangeLoop()
    setRangeDraft(null)
  }, [stopRangeLoop])

  return {
    rangeTriggerRef,
    rangeEditorId,
    rangeEditor,
    showRangeBar,
    clearRangeDraft,
    closeRangeEditor,
    toggleRangeEditor,
    selectRangeCaption,
    setRangeEndpointByShortcut,
    cancelRangeByShortcut,
    chooseRangeEndpoint,
    stopRange,
  }
}
