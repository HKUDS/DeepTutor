'use client'

import type { SchemaDictationProgress } from "@/contracts/generated/api"
import { useRouter } from 'next/navigation'
import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { listeningRoute } from '@/lib/learning-routes'
import { randomUuid } from '@/lib/random-uuid'
import { getSessionOrganization } from '@/lib/session-api'
import { notifySessionsChanged, subscribeSessionChanges } from '@/lib/session-events'
import { scopedUrl } from '@/lib/workspace-scope'
import { ApiError } from '@/shared/api/errors'
import type { ListeningPlayback, ReportListeningPlayback } from './ListeningPlaybackControls'
import {
  createListeningSession,
  detectLocalMediaKind,
  listeningFileUrl,
  type ListeningImport,
  type ListeningMedia,
} from './media'

export type ListeningSessionState = {
  id: string
  media: ListeningMedia
  title?: string
  dictation?: SchemaDictationProgress
}

export function useListeningSession(sessionId?: string) {
  const router = useRouter()
  const importRequest = useRef<AbortController | null>(null)
  const retryImport = useRef<{ key: string; requestId: string } | null>(null)

  const [session, setSession] = useState<ListeningSessionState | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [failedMedia, setFailedMedia] = useState<ListeningMedia | null>(null)
  const [playbackState, setPlaybackState] = useState<{
    media: ListeningMedia
    playback: ListeningPlayback
  } | null>(null)
  const [url, setUrl] = useState('')
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState('')

  const media = session?.media ?? null
  const localMedia = media?.provider === 'local' ? media : null
  const remoteVideo = media?.provider === 'youtube' || media?.provider === 'bilibili' ? media : null
  const audioLink = media?.provider === 'audio-link' ? media : null
  const canTranscribeMedia = Boolean(localMedia || audioLink)
  const audio = audioLink ?? (localMedia?.kind === 'audio' ? localMedia : null)
  const localUrl = localMedia && session ? listeningFileUrl(session.id) : undefined
  const audioUrl = audioLink?.url ?? localUrl
  const originalUrl = audioLink?.url ?? remoteVideo?.original_url
  const playbackError = media !== null && failedMedia === media
  const playback = !playbackError && playbackState?.media === media ? playbackState.playback : null

  const reportPlaybackError = useCallback(() => setFailedMedia(media), [media])

  const reportPlayback = useCallback<ReportListeningPlayback>((controller, playing, rates, ended) => {
    if (!media) return
    const length = controller.duration()
    const duration = Number.isFinite(length) && length > 0 ? length : 0
    const time = Math.max(0, Math.min(controller.currentTime(), duration || Infinity))
    const rate = controller.playbackRate()
    setPlaybackState(previous => {
      const lastPlayback = previous?.playback
      if (
        previous?.media === media &&
        lastPlayback?.controller === controller &&
        lastPlayback.time === time &&
        lastPlayback.duration === duration &&
        lastPlayback.playing === playing &&
        lastPlayback.rate === rate &&
        lastPlayback.rates === rates &&
        lastPlayback.ended === ended
      ) {
        return previous
      }
      return { media, playback: { controller, time, duration, playing, ended, rate, rates } }
    })
  }, [media])

  useEffect(() => {
    if (!sessionId) return
    let pending: AbortController | undefined
    const refresh = () => {
      pending?.abort()
      const request = new AbortController()
      pending = request
      void getSessionOrganization(encodeURIComponent(sessionId), undefined, request.signal).then(
        ({ preferences, title }) => {
          if (request.signal.aborted) return
          const savedMedia = preferences?.listening_media
          if (!savedMedia) {
            setLoadError(true)
            return
          }
          setLoadError(false)
          setSession(current => current?.id === sessionId
            ? { ...current, title }
            : { id: sessionId, media: savedMedia, title, dictation: preferences?.listening_dictation })
        },
        () => {
          if (!request.signal.aborted) setLoadError(true)
        },
      )
    }
    refresh()
    const unsubscribe = subscribeSessionChanges(refresh)
    return () => {
      unsubscribe()
      pending?.abort()
    }
  }, [sessionId])

  useEffect(() => () => {
    importRequest.current?.abort()
  }, [])

  const importMedia = useCallback(async (input: ListeningImport) => {
    if (importRequest.current) return
    const key = 'file' in input
      ? JSON.stringify([input.kind, input.file.name, input.file.size, input.file.lastModified])
      : input.url
    const requestId = retryImport.current?.key === key ? retryImport.current.requestId : randomUuid()
    retryImport.current = { key, requestId }
    const request = new AbortController()
    importRequest.current = request
    setImporting(true)
    setImportError('')
    try {
      const saved = await createListeningSession(input, requestId, request.signal)
      if (!request.signal.aborted) {
        retryImport.current = null
        setSession({ id: saved.session_id, media: saved.media })
        notifySessionsChanged()
        router.replace(scopedUrl(listeningRoute(saved.session_id)))
      }
    } catch (error) {
      if (!request.signal.aborted) {
        const status = error instanceof ApiError ? error.status : undefined
        setImportError('file' in input
          ? status === 413
            ? 'languageLearning.listening.fileTooLarge'
            : status === 415
              ? 'languageLearning.listening.invalidMediaFile'
              : 'languageLearning.listening.fileImportError'
          : status === 400
            ? 'languageLearning.listening.unsupportedLink'
            : 'languageLearning.listening.importError')
      }
    } finally {
      if (importRequest.current === request) {
        importRequest.current = null
        setImporting(false)
      }
    }
  }, [router])

  const selectFile = useCallback((event: ChangeEvent<HTMLInputElement>, kind: 'audio' | 'video') => {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (file) void importMedia({ file, kind })
  }, [importMedia])

  const dropFile = useCallback((file: File) => {
    const kind = detectLocalMediaKind(file)
    if (!kind) {
      setImportError('languageLearning.listening.invalidMediaFile')
      return
    }
    void importMedia({ file, kind })
  }, [importMedia])

  const importLink = useCallback((event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (url.trim()) void importMedia({ url: url.trim() })
  }, [importMedia, url])

  const openingSession = Boolean(sessionId && !session && !loadError)
  const showImport = !openingSession && !media
  const title = session?.title?.trim() || (media && ('name' in media ? media.name : media.video_id))

  return {
    session,
    loadError,
    openingSession,
    showImport,
    title,
    media,
    localMedia,
    remoteVideo,
    audioLink,
    canTranscribeMedia,
    audio,
    audioUrl,
    originalUrl,
    playback,
    playbackError,
    reportPlayback,
    reportPlaybackError,
    url,
    setUrl,
    importing,
    importError,
    importLink,
    selectFile,
    dropFile,
  }
}
