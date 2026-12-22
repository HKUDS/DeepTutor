'use client'

import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { readCaptionFile, splitCaptionTranslation } from './caption-file'
import { normalizeCaptionOffset, shiftCaptionCues } from './caption-timing'
import {
  loadListeningCaptionTrack,
  loadListeningCaptions,
  removeListeningCaptionTrack,
  saveListeningCaptionTrack,
  type ListeningCaptions,
  type ListeningCaptionTrack,
  type ListeningSource,
} from './media'

const OFFSET_SAVE_DELAY_MS = 400

type CaptionImport = {
  sessionId: string
  status: 'importing' | 'removing' | 'ready' | 'load-error' | 'invalid-file' | 'save-error'
  track?: ListeningCaptionTrack
}

export function useListeningCaptions({
  sessionId,
  remoteVideo,
  onCaptionsChanged,
  onCaptionsRemoved,
}: {
  sessionId?: string
  remoteVideo: ListeningSource | null
  onCaptionsChanged?: () => void
  onCaptionsRemoved?: () => void
}) {
  const { t } = useTranslation()
  const focusCaptionImport = useRef(false)
  const captionRequest = useRef<AbortController | null>(null)
  const offsetSaveTimer = useRef<number | null>(null)
  const offsetSaveRequest = useRef<AbortController | null>(null)

  const [restoreAttempt, setRestoreAttempt] = useState(0)
  const [captionResult, setCaptionResult] = useState<{
    source: ListeningSource
    captions: ListeningCaptions | null
  } | null>(null)
  const [captionImport, setCaptionImport] = useState<CaptionImport | null>(null)
  const [remoteCaptionOffset, setRemoteCaptionOffset] = useState<{
    source: ListeningSource
    offset: number
  } | null>(null)

  const activeCaptionImport = captionImport?.sessionId === sessionId ? captionImport : null
  const currentCaptions = remoteVideo && captionResult?.source === remoteVideo ? captionResult : null

  const cancelPendingOffsetSave = useCallback(() => {
    if (offsetSaveTimer.current !== null) {
      window.clearTimeout(offsetSaveTimer.current)
      offsetSaveTimer.current = null
    }
    offsetSaveRequest.current?.abort()
    offsetSaveRequest.current = null
  }, [])

  useEffect(() => {
    if (!sessionId) return
    const request = new AbortController()
    void loadListeningCaptionTrack(sessionId, request.signal).then(
      (track) => {
        if (!request.signal.aborted) {
          setCaptionImport({ sessionId, status: 'ready', track: track ?? undefined })
        }
      },
      () => {
        if (!request.signal.aborted) {
          setCaptionImport({ sessionId, status: 'load-error' })
        }
      },
    )
    return () => {
      request.abort()
      captionRequest.current?.abort()
      captionRequest.current = null
      cancelPendingOffsetSave()
    }
  }, [cancelPendingOffsetSave, restoreAttempt, sessionId])

  const importedTrack = activeCaptionImport?.track
  const needsPlatformCaptions = Boolean(
    activeCaptionImport &&
      activeCaptionImport.status !== 'load-error' &&
      !importedTrack &&
      !currentCaptions,
  )

  useEffect(() => {
    if (!sessionId || !remoteVideo || !needsPlatformCaptions) return
    const request = new AbortController()
    void loadListeningCaptions(sessionId, remoteVideo, request.signal).then(
      (captions) => {
        if (!request.signal.aborted) setCaptionResult({ source: remoteVideo, captions })
      },
      () => {
        if (!request.signal.aborted) setCaptionResult({ source: remoteVideo, captions: null })
      },
    )
    return () => request.abort()
  }, [needsPlatformCaptions, remoteVideo, sessionId])

  const captionCues = importedTrack?.cues ?? currentCaptions?.captions?.cues
  const captionOffset = importedTrack
    ? normalizeCaptionOffset(importedTrack.offset_seconds ?? 0)
    : remoteVideo && remoteCaptionOffset?.source === remoteVideo
      ? remoteCaptionOffset.offset
      : 0

  const sortedCaptionCues = useMemo(
    () => [...(captionCues ?? [])].sort((a, b) => a.start_seconds - b.start_seconds),
    [captionCues],
  )
  const captionRows = useMemo(
    () => shiftCaptionCues(sortedCaptionCues, captionOffset),
    [sortedCaptionCues, captionOffset],
  )
  const hasCaptions = captionRows.length > 0

  const updateCaptionOffset = useCallback((nextOffset: number) => {
    const normalized = normalizeCaptionOffset(nextOffset)
    if (importedTrack && sessionId) {
      if (captionRequest.current) return
      const updatedTrack: ListeningCaptionTrack = { ...importedTrack, offset_seconds: normalized }
      setCaptionImport({ sessionId, status: 'ready', track: updatedTrack })
      cancelPendingOffsetSave()
      offsetSaveTimer.current = window.setTimeout(() => {
        offsetSaveTimer.current = null
        const request = new AbortController()
        offsetSaveRequest.current = request
        void saveListeningCaptionTrack(sessionId, updatedTrack, request.signal).catch(() => {
          if (!request.signal.aborted) {
            setCaptionImport(current => current?.sessionId === sessionId
              ? { ...current, status: 'save-error' }
              : current)
          }
        }).finally(() => {
          if (offsetSaveRequest.current === request) offsetSaveRequest.current = null
        })
      }, OFFSET_SAVE_DELAY_MS)
      return
    }
    if (remoteVideo) {
      setRemoteCaptionOffset({ source: remoteVideo, offset: normalized })
    }
  }, [cancelPendingOffsetSave, importedTrack, remoteVideo, sessionId])

  const changeCaptionFile = useCallback(async (file?: File) => {
    if (!sessionId || !activeCaptionImport || captionRequest.current) return
    cancelPendingOffsetSave()
    const request = new AbortController()
    captionRequest.current = request
    setCaptionImport({ ...activeCaptionImport, status: file ? 'importing' : 'removing' })
    let errorStatus: CaptionImport['status'] = 'invalid-file'
    try {
      const track = file ? { name: file.name, cues: await readCaptionFile(file), offset_seconds: 0 } : undefined
      if (request.signal.aborted) return
      errorStatus = 'save-error'
      if (track) await saveListeningCaptionTrack(sessionId, track, request.signal)
      else await removeListeningCaptionTrack(sessionId, request.signal)
      if (request.signal.aborted) return
      if (!track) {
        focusCaptionImport.current = true
        onCaptionsRemoved?.()
      }
      onCaptionsChanged?.()
      setCaptionImport({ sessionId, status: 'ready', track })
    } catch {
      if (!request.signal.aborted) {
        setCaptionImport({ ...activeCaptionImport, status: errorStatus })
      }
    } finally {
      if (captionRequest.current === request) captionRequest.current = null
    }
  }, [activeCaptionImport, cancelPendingOffsetSave, onCaptionsChanged, onCaptionsRemoved, sessionId])

  const selectCaptionFile = useCallback((event: ChangeEvent<HTMLInputElement>) => {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (file) void changeCaptionFile(file)
  }, [changeCaptionFile])

  const applyGeneratedTrack = useCallback((targetSessionId: string, track: ListeningCaptionTrack) => {
    setCaptionImport({ sessionId: targetSessionId, status: 'ready', track })
  }, [])

  const captionSourceText = useCallback((index: number) => {
    const cue = captionRows[index]
    if (!cue) return ''
    return splitCaptionTranslation(cue.text)?.original ?? cue.text
  }, [captionRows])

  const retryCaptions = useCallback(() => {
    setCaptionImport(null)
    setCaptionResult(null)
    setRestoreAttempt(attempt => attempt + 1)
  }, [])

  const loadingCaptionTrack = activeCaptionImport === null
  const loadingRemoteCaptions = Boolean(remoteVideo && needsPlatformCaptions)
  const pendingCaptionLabel = activeCaptionImport?.status === 'importing'
    ? t('languageLearning.listening.importing')
    : activeCaptionImport?.status === 'removing' ? t('Saving…') : ''
  const captionErrorKey = activeCaptionImport?.status === 'invalid-file'
    ? 'languageLearning.listening.invalidCaptionFile'
    : activeCaptionImport?.status === 'save-error'
      ? 'languageLearning.listening.captionSaveError'
      : activeCaptionImport?.status === 'load-error' ? 'languageLearning.listening.captionRestoreError' : null

  return {
    importedTrack,
    currentCaptions,
    retryCaptions,
    captionRows,
    captionOffset,
    hasCaptions,
    loadingCaptionTrack,
    loadingRemoteCaptions,
    pendingCaptionLabel,
    captionErrorKey,
    focusCaptionImportRef: focusCaptionImport,
    updateCaptionOffset,
    selectCaptionFile,
    changeCaptionFile,
    applyGeneratedTrack,
    captionSourceText,
  }
}
