'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  cancelListeningTranscription,
  loadListeningTranscriptionStatus,
  streamListeningTranscription,
  subscribeListeningTranscription,
  type ListeningCaptionTrack,
  type ListeningTranscriptionStage,
  type ListeningTranscriptionStreamEvent,
} from './media'

const TRANSCRIPTION_ERROR_KEY_BY_CODE: Record<string, string> = {
  stt_not_configured: 'languageLearning.listening.transcribeNoModel',
  ffmpeg_missing: 'languageLearning.listening.transcribeNoFfmpeg',
  no_speech: 'languageLearning.listening.transcribeNoSpeech',
  audio_download_failed: 'languageLearning.listening.transcribeDownloadError',
  audio_too_large: 'languageLearning.listening.transcribeDownloadError',
}

export function useCaptionTranscription({
  sessionId,
  canTranscribeMedia,
  isAudioLink,
  onTrackGenerated,
}: {
  sessionId?: string
  canTranscribeMedia: boolean
  isAudioLink: boolean
  onTrackGenerated: (sessionId: string, track: ListeningCaptionTrack) => void
}) {
  const { t } = useTranslation()
  const transcriptionRequest = useRef<AbortController | null>(null)
  const [transcribingCaptions, setTranscribingCaptions] = useState(false)
  const [transcriptionProgress, setTranscriptionProgress] = useState<{
    stage: ListeningTranscriptionStage
    completed: number
    total: number
  } | null>(null)
  const [transcriptionErrorKey, setTranscriptionErrorKey] = useState<string | null>(null)
  const [stateSessionId, setStateSessionId] = useState(sessionId)

  // Reset session-scoped display state before rendering a different session.
  if (stateSessionId !== sessionId) {
    setStateSessionId(sessionId)
    setTranscribingCaptions(false)
    setTranscriptionProgress(null)
    setTranscriptionErrorKey(null)
  }

  useEffect(() => () => {
    transcriptionRequest.current?.abort()
    transcriptionRequest.current = null
  }, [sessionId])

  const attachTranscriptionStream = useCallback((
    sessionIdToAttach: string,
    openStream: (
      onEvent: (event: ListeningTranscriptionStreamEvent) => void,
      signal: AbortSignal,
    ) => Promise<void>,
    initialProgress: { stage: ListeningTranscriptionStage; completed: number; total: number },
  ) => {
    transcriptionRequest.current?.abort()
    const controller = new AbortController()
    transcriptionRequest.current = controller
    setTranscribingCaptions(true)
    setTranscriptionErrorKey(null)
    setTranscriptionProgress(initialProgress)
    let finishedCleanly = false

    void openStream(
      (event) => {
        if (controller.signal.aborted) return
        if (event.type === 'start' || event.type === 'progress') {
          setTranscriptionProgress({
            stage: event.stage,
            completed: event.completed,
            total: event.total,
          })
        } else if (event.type === 'done') {
          finishedCleanly = true
          if (event.track) {
            onTrackGenerated(sessionIdToAttach, event.track)
          }
        } else if (event.type === 'error') {
          finishedCleanly = true
          setTranscriptionErrorKey(
            (event.code && TRANSCRIPTION_ERROR_KEY_BY_CODE[event.code]) ||
              'languageLearning.listening.transcribeError',
          )
        }
      },
      controller.signal,
    ).catch(() => {
      if (controller.signal.aborted) return
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      setTranscriptionErrorKey('languageLearning.listening.transcribeError')
    }).finally(() => {
      if (transcriptionRequest.current !== controller) return
      transcriptionRequest.current = null
      if (
        finishedCleanly ||
        controller.signal.aborted ||
        (typeof document !== 'undefined' && document.visibilityState !== 'hidden')
      ) {
        setTranscribingCaptions(false)
        setTranscriptionProgress(null)
      }
    })
  }, [onTrackGenerated])

  const syncTranscriptionState = useCallback((sessionIdToSync: string, signal: AbortSignal) => {
    void loadListeningTranscriptionStatus(sessionIdToSync, signal).then(
      (state) => {
        if (signal.aborted) return
        if (state.active) {
          if (!transcriptionRequest.current) {
            attachTranscriptionStream(
              sessionIdToSync,
              (onEvent, streamSignal) => subscribeListeningTranscription(sessionIdToSync, onEvent, streamSignal),
              { stage: state.stage, completed: state.completed, total: state.total },
            )
          }
        } else if (!transcriptionRequest.current) {
          setTranscribingCaptions(false)
          setTranscriptionProgress(null)
        }
      },
      () => {},
    )
  }, [attachTranscriptionStream])

  useEffect(() => {
    if (!sessionId || !canTranscribeMedia) return
    const request = new AbortController()
    syncTranscriptionState(sessionId, request.signal)

    const onVisibilityOrFocus = () => {
      if (document.visibilityState === 'visible') {
        syncTranscriptionState(sessionId, request.signal)
      }
    }
    document.addEventListener('visibilitychange', onVisibilityOrFocus)
    window.addEventListener('focus', onVisibilityOrFocus)
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityOrFocus)
      window.removeEventListener('focus', onVisibilityOrFocus)
      request.abort()
    }
  }, [canTranscribeMedia, sessionId, syncTranscriptionState])

  const startCaptionTranscription = useCallback(() => {
    if (!sessionId || !canTranscribeMedia || transcribingCaptions) return
    attachTranscriptionStream(
      sessionId,
      (onEvent, signal) => streamListeningTranscription(sessionId, onEvent, signal),
      { stage: isAudioLink ? 'downloading' : 'extracting', completed: 0, total: 0 },
    )
  }, [attachTranscriptionStream, canTranscribeMedia, isAudioLink, sessionId, transcribingCaptions])

  const cancelCaptionTranscription = useCallback(() => {
    if (!sessionId) return
    transcriptionRequest.current?.abort()
    transcriptionRequest.current = null
    setTranscribingCaptions(false)
    setTranscriptionProgress(null)
    void cancelListeningTranscription(sessionId).catch(() => {})
  }, [sessionId])

  const transcribingLabel = useMemo(() => {
    if (!transcribingCaptions) return ''
    if (transcriptionProgress?.stage === 'downloading') {
      return t('languageLearning.listening.transcribingDownloading')
    }
    if (transcriptionProgress?.stage === 'extracting') {
      return t('languageLearning.listening.transcribingExtracting')
    }
    if (transcriptionProgress && transcriptionProgress.total > 0) {
      return t('languageLearning.listening.transcribingProgress', {
        completed: transcriptionProgress.completed,
        total: transcriptionProgress.total,
      })
    }
    return t('languageLearning.listening.transcribing')
  }, [t, transcribingCaptions, transcriptionProgress])

  return {
    transcribingCaptions,
    transcribingLabel,
    transcriptionErrorKey,
    startCaptionTranscription,
    cancelCaptionTranscription,
  }
}
