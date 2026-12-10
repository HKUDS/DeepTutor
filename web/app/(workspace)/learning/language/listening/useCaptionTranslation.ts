'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { ApiError } from '@/shared/api/errors'
import { isPredominantlyChinese, splitCaptionTranslation } from './caption-file'
import {
  cancelListeningTranslations,
  loadListeningTranslations,
  normalizeSpeechSentence,
  streamListeningTranslations,
  subscribeListeningTranslations,
  type ListeningTranslationStreamEvent,
} from './media'

export function useCaptionTranslation({
  sessionId,
  hasCaptions,
  captionRows,
}: {
  sessionId?: string
  hasCaptions: boolean
  captionRows: readonly SchemaCaptionCue[]
}) {
  const translationRequest = useRef<AbortController | null>(null)
  const [captionTranslations, setCaptionTranslations] = useState<Record<string, string>>({})
  const [translatingCaptions, setTranslatingCaptions] = useState(false)
  const [translationProgress, setTranslationProgress] = useState<{
    completed: number
    total: number
  } | null>(null)
  const [translationErrorKey, setTranslationErrorKey] = useState<string | null>(null)
  const [stateSessionId, setStateSessionId] = useState(sessionId)

  if (stateSessionId !== sessionId) {
    setStateSessionId(sessionId)
    setCaptionTranslations({})
    setTranslatingCaptions(false)
    setTranslationProgress(null)
    setTranslationErrorKey(null)
  }

  const resetTranslations = useCallback(() => {
    translationRequest.current?.abort()
    translationRequest.current = null
    setCaptionTranslations({})
    setTranslatingCaptions(false)
    setTranslationProgress(null)
    setTranslationErrorKey(null)
  }, [])

  useEffect(() => () => {
    translationRequest.current?.abort()
    translationRequest.current = null
  }, [sessionId])

  const attachTranslationStream = useCallback((
    runStream: (
      onEvent: (event: ListeningTranslationStreamEvent) => void,
      signal: AbortSignal,
    ) => Promise<void>,
    initialProgress?: { completed: number; total: number } | null,
  ) => {
    translationRequest.current?.abort()
    const controller = new AbortController()
    translationRequest.current = controller
    setTranslatingCaptions(true)
    setTranslationErrorKey(null)
    if (initialProgress) {
      setTranslationProgress(initialProgress)
    }

    let finishedCleanly = false
    void runStream(
      (event) => {
        if (controller.signal.aborted) return
        if (event.type === 'start') {
          setTranslationProgress({ completed: event.completed, total: event.total })
        } else if (event.type === 'batch') {
          if (Object.keys(event.translations).length > 0) {
            setCaptionTranslations(current => ({ ...current, ...event.translations }))
          }
          setTranslationProgress({ completed: event.completed, total: event.total })
        } else if (event.type === 'done') {
          finishedCleanly = true
          setTranslationProgress({ completed: event.completed, total: event.total })
        } else if (event.type === 'error') {
          finishedCleanly = true
          setTranslationErrorKey(
            event.code === 'no_model'
              ? 'languageLearning.listening.translationNoModel'
              : 'languageLearning.listening.translationError',
          )
        }
      },
      controller.signal,
    ).catch((error) => {
      if (controller.signal.aborted) return
      // When the browser suspends a background tab and drops the stream,
      // avoid flashing an error; the backend job keeps running and we resync on focus.
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      const status = error instanceof ApiError ? error.status : undefined
      setTranslationErrorKey(
        status === 503
          ? 'languageLearning.listening.translationNoModel'
          : 'languageLearning.listening.translationError',
      )
    }).finally(() => {
      if (translationRequest.current !== controller) return
      translationRequest.current = null
      if (
        finishedCleanly ||
        controller.signal.aborted ||
        (typeof document !== 'undefined' && document.visibilityState !== 'hidden')
      ) {
        setTranslatingCaptions(false)
        setTranslationProgress(null)
      }
    })
  }, [])

  const syncTranslationState = useCallback((sessionIdToSync: string, signal: AbortSignal) => {
    void loadListeningTranslations(sessionIdToSync, signal).then(
      (state) => {
        if (signal.aborted) return
        if (Object.keys(state.translations).length > 0) {
          setCaptionTranslations(current => ({ ...current, ...state.translations }))
        }
        if (state.active) {
          if (!translationRequest.current) {
            attachTranslationStream(
              (onEvent, streamSignal) => subscribeListeningTranslations(sessionIdToSync, onEvent, streamSignal),
              state.total ? { completed: state.completed ?? 0, total: state.total } : null,
            )
          }
        } else if (!translationRequest.current) {
          setTranslatingCaptions(false)
          setTranslationProgress(null)
        }
      },
      () => {},
    )
  }, [attachTranslationStream])

  useEffect(() => {
    if (!sessionId || !hasCaptions) return
    const request = new AbortController()
    syncTranslationState(sessionId, request.signal)

    const onVisibilityOrFocus = () => {
      if (document.visibilityState === 'visible') {
        syncTranslationState(sessionId, request.signal)
      }
    }
    document.addEventListener('visibilitychange', onVisibilityOrFocus)
    window.addEventListener('focus', onVisibilityOrFocus)
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityOrFocus)
      window.removeEventListener('focus', onVisibilityOrFocus)
      request.abort()
    }
  }, [hasCaptions, sessionId, syncTranslationState])

  const translatableSentences = useMemo(() => {
    const result: string[] = []
    const seen = new Set<string>()
    for (const cue of captionRows) {
      if (splitCaptionTranslation(cue.text)) continue
      if (isPredominantlyChinese(cue.text)) continue
      const key = normalizeSpeechSentence(cue.text)
      if (key && !seen.has(key)) {
        seen.add(key)
        result.push(key)
      }
    }
    return result
  }, [captionRows])

  const missingTranslationCount = useMemo(
    () => translatableSentences.filter(sentence => !captionTranslations[sentence]).length,
    [translatableSentences, captionTranslations],
  )
  const translateDisabled = !translatingCaptions && missingTranslationCount === 0
  const showTranslateButton = Boolean(sessionId && hasCaptions)

  const handleTranslateButtonClick = useCallback(() => {
    if (!sessionId || translatableSentences.length === 0) return

    if (translatingCaptions) {
      translationRequest.current?.abort()
      translationRequest.current = null
      setTranslatingCaptions(false)
      setTranslationProgress(null)
      void cancelListeningTranslations(sessionId).catch(() => {})
      return
    }

    if (missingTranslationCount === 0) return

    attachTranslationStream(
      (onEvent, signal) => streamListeningTranslations(
        sessionId,
        { sentences: translatableSentences, target_language: 'zh' },
        onEvent,
        signal,
      ),
      {
        completed: translatableSentences.length - missingTranslationCount,
        total: translatableSentences.length,
      },
    )
  }, [attachTranslationStream, missingTranslationCount, sessionId, translatableSentences, translatingCaptions])

  return {
    captionTranslations,
    translatingCaptions,
    translationProgress,
    translationErrorKey,
    translateDisabled,
    showTranslateButton,
    handleTranslateButtonClick,
    resetTranslations,
  }
}
