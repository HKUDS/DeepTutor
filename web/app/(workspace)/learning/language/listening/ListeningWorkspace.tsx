'use client'

import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { ArrowLeft, Captions, ExternalLink, Film, FolderOpen, Headphones, MessageCircle } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { FeaturePage, PageHeader, pageActionClass } from '@/components/layout/FeaturePage'
import { LANGUAGE_HOME, listeningRoute } from '@/lib/learning-routes'
import { randomUuid } from '@/lib/random-uuid'
import { getSession } from '@/lib/session-api'
import { notifySessionsChanged } from '@/lib/session-events'
import { scopedUrl } from '@/lib/workspace-scope'
import { ApiError } from '@/shared/api/errors'
import { BilibiliListeningPlayer } from './BilibiliListeningPlayer'
import { YouTubeListeningPlayer } from './YouTubeListeningPlayer'
import { readCaptionFile, type ImportedCaptionCue } from './caption-file'
import {
  audioFileAccept,
  createListeningSession,
  formatCueTime,
  listeningFileUrl,
  loadListeningCaptions,
  type ListeningCaptions,
  type ListeningImport,
  type ListeningMedia,
  type ListeningSource,
} from './media'
import styles from './listening.module.css'

type ImportedCaptions = { name: string; cues: ImportedCaptionCue[] }
type CaptionImport = {
  status: 'reading' | 'ready' | 'error'
  track?: ImportedCaptions
}

export function ListeningWorkspace({ sessionId }: { sessionId?: string }) {
  const { t } = useTranslation()
  const router = useRouter()
  const audioInput = useRef<HTMLInputElement>(null)
  const videoInput = useRef<HTMLInputElement>(null)
  const captionInput = useRef<HTMLInputElement>(null)
  const importRequest = useRef<AbortController | null>(null)
  const retryImport = useRef<{ key: string; requestId: string } | null>(null)
  const captionRead = useRef<AbortController | null>(null)
  const [session, setSession] = useState<{ id: string; media: ListeningMedia } | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [failedMedia, setFailedMedia] = useState<ListeningMedia | null>(null)
  const [changingMedia, setChangingMedia] = useState(false)
  const [url, setUrl] = useState('')
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState('')
  const [captionResult, setCaptionResult] = useState<{
    source: ListeningSource
    captions: ListeningCaptions | null
  } | null>(null)
  const [captionImport, setCaptionImport] = useState<CaptionImport | null>(null)
  const media = session?.media ?? null
  const localMedia = media?.provider === 'local' ? media : null
  const remoteVideo = media?.provider === 'youtube' || media?.provider === 'bilibili' ? media : null
  const audioLink = media?.provider === 'audio-link' ? media : null
  const audio = audioLink ?? (localMedia?.kind === 'audio' ? localMedia : null)
  const localUrl = localMedia && session ? listeningFileUrl(session.id) : undefined
  const audioUrl = audioLink?.url ?? localUrl
  const originalUrl = audioLink?.url ?? remoteVideo?.original_url
  const playbackError = media !== null && failedMedia === media
  const reportPlaybackError = useCallback(() => setFailedMedia(media), [media])
  const currentCaptions = remoteVideo && captionResult?.source === remoteVideo ? captionResult : null

  useEffect(() => {
    if (!sessionId) return
    const request = new AbortController()
    void getSession(encodeURIComponent(sessionId), request.signal).then(
      ({ preferences }) => {
        if (request.signal.aborted) return
        if (preferences?.listening_media) setSession({ id: sessionId, media: preferences.listening_media })
        else setLoadError(true)
      },
      () => {
        if (!request.signal.aborted) setLoadError(true)
      },
    )
    return () => request.abort()
  }, [sessionId])

  useEffect(() => () => {
    importRequest.current?.abort()
    captionRead.current?.abort()
  }, [])

  useEffect(() => {
    if (!remoteVideo) return
    const request = new AbortController()
    void loadListeningCaptions(remoteVideo, request.signal).then(
      (captions) => {
        if (!request.signal.aborted) setCaptionResult({ source: remoteVideo, captions })
      },
      () => {
        if (!request.signal.aborted) setCaptionResult({ source: remoteVideo, captions: null })
      },
    )
    return () => request.abort()
  }, [remoteVideo])

  function closeImport() {
    retryImport.current = null
    setImportError('')
    setChangingMedia(false)
    setUrl('')
  }

  function removeCaptionFile() {
    captionRead.current?.abort()
    setCaptionImport(null)
  }

  async function selectCaptionFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (!file) return

    captionRead.current?.abort()
    const request = new AbortController()
    captionRead.current = request
    setCaptionImport({ status: 'reading', track: captionImport?.track })
    try {
      const cues = await readCaptionFile(file)
      if (!request.signal.aborted) {
        setCaptionImport({ status: 'ready', track: { name: file.name, cues } })
      }
    } catch {
      if (!request.signal.aborted) {
        setCaptionImport({ status: 'error', track: captionImport?.track })
      }
    } finally {
      if (captionRead.current === request) captionRead.current = null
    }
  }

  function selectFile(event: ChangeEvent<HTMLInputElement>, kind: 'audio' | 'video') {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (file) void importMedia({ file, kind })
  }

  function importLink(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (url.trim()) void importMedia({ url: url.trim() })
  }

  async function importMedia(input: ListeningImport) {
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
        removeCaptionFile()
        setFailedMedia(null)
        setSession({ id: saved.session_id, media: saved.media })
        closeImport()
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
  }

  const openingSession = Boolean(sessionId && !session && !loadError)
  const showImport = !openingSession && (!media || changingMedia)
  const importedTrack = captionImport?.track
  const captionRows = importedTrack?.cues ?? currentCaptions?.captions?.cues ?? []
  const readingCaptions = captionImport?.status === 'reading'

  return (
    <FeaturePage className={styles.page}>
      <PageHeader
        title={t('languageLearning.listening')}
        action={
          <Link href={LANGUAGE_HOME} className={pageActionClass('secondary')}>
            <ArrowLeft size={14} aria-hidden />
            {t('navigation.languageLearning')}
          </Link>
        }
      />
      {openingSession && <p role="status">{t('languageLearning.listening.openingSession')}</p>}
      {loadError && !session && <p role="alert" className="mb-3 text-sm text-destructive">{t('languageLearning.listening.sessionError')}</p>}
      <input ref={audioInput} type="file" accept={audioFileAccept} hidden onChange={event => selectFile(event, 'audio')} />
      <input ref={videoInput} type="file" accept="video/*,.mp4,.webm,.mov" hidden onChange={event => selectFile(event, 'video')} />
      {showImport && (
        <section
          aria-labelledby="listening-import-heading"
          className={`${media ? 'mb-3' : styles.firstImport} rounded-2xl border border-border bg-card p-4 shadow-sm sm:p-6`}
        >
          <h2 id="listening-import-heading" className="mb-4 text-lg font-semibold">
            {t(media ? 'languageLearning.listening.changeMedia' : 'languageLearning.listening.importMedia')}
          </h2>
          <form className="flex flex-wrap items-stretch gap-2" onSubmit={importLink}>
            <label htmlFor="listening-media-link" className="sr-only">{t('languageLearning.listening.mediaLink')}</label>
            <input
              id="listening-media-link"
              type="url"
              value={url}
              maxLength={2048}
              placeholder={t('languageLearning.listening.linkPlaceholder')}
              onChange={event => setUrl(event.target.value)}
              className="min-h-11 min-w-0 flex-[1_1_16rem] rounded-lg border border-border bg-background px-3 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
            />
            <button type="submit" disabled={importing || !url.trim()} className={pageActionClass()}>
              {t(importing ? 'languageLearning.listening.importing' : 'languageLearning.listening.importLink')}
            </button>
          </form>
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={importing} className={pageActionClass('secondary')} onClick={() => audioInput.current?.click()}>
                <Headphones size={15} aria-hidden />
                {t('languageLearning.listening.chooseAudio')}
              </button>
              <button type="button" disabled={importing} className={pageActionClass('secondary')} onClick={() => videoInput.current?.click()}>
                <FolderOpen size={15} aria-hidden />
                {t('languageLearning.listening.chooseVideo')}
              </button>
            </div>
            {media && (
              <button type="button" disabled={importing} className={pageActionClass('secondary')} onClick={closeImport}>
                {t('Cancel')}
              </button>
            )}
          </div>
          {importError && <p role="alert" className="mt-3 text-sm text-destructive">{t(importError)}</p>}
        </section>
      )}
      {media && (
        <div className={styles.layout}>
          <section className="flex min-w-0 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-sm" aria-labelledby="listening-player-heading">
            <div className="flex min-h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
              <h2 id="listening-player-heading" className="flex items-center gap-2 text-sm font-semibold">
                {audio
                  ? <Headphones size={17} aria-hidden className="shrink-0 text-muted-foreground" />
                  : <Film size={17} aria-hidden className="shrink-0 text-muted-foreground" />}
                {t(audio ? 'languageLearning.listening.audioPlayer' : 'languageLearning.listening.player')}
              </h2>
              <div className="flex flex-wrap justify-end gap-2 py-1">
                {session && (
                  <Link href={scopedUrl(`/chat/${encodeURIComponent(session.id)}`)} className={pageActionClass('secondary')}>
                    <MessageCircle size={15} aria-hidden />
                    {t('Open chat session')}
                  </Link>
                )}
                {!showImport && (
                  <button
                    type="button"
                    className={pageActionClass('secondary')}
                    onClick={() => setChangingMedia(true)}
                  >
                    {t('languageLearning.listening.changeMedia')}
                  </button>
                )}
                {originalUrl && (
                  <a href={originalUrl} target="_blank" rel="noopener noreferrer" className={pageActionClass('secondary')}>
                    <ExternalLink size={15} aria-hidden />
                    {t('languageLearning.listening.openOriginal')}
                  </a>
                )}
              </div>
            </div>

            {remoteVideo && playbackError && (
              <p role="alert" className="shrink-0 border-b border-border px-4 py-2 text-sm text-muted-foreground">
                {t('languageLearning.listening.embedError')}
              </p>
            )}
            <div className={`${audio ? 'flex-1' : styles.stage} relative flex min-h-48 items-center justify-center overflow-hidden bg-slate-950 text-white`}>
              {audio && !playbackError ? (
                <div className="flex w-full max-w-lg flex-col items-center gap-3 px-4 py-6 sm:px-8">
                  <p className="max-w-full break-words text-center text-sm font-medium">{audio.name}</p>
                  <audio
                    key={audioUrl}
                    src={audioUrl}
                    aria-label={audio.name}
                    className="w-full"
                    controls
                    preload="metadata"
                    onError={reportPlaybackError}
                  />
                </div>
              ) : remoteVideo?.provider === 'youtube' ? (
                <YouTubeListeningPlayer key={remoteVideo.original_url} source={remoteVideo} onError={reportPlaybackError} />
              ) : remoteVideo?.provider === 'bilibili' ? (
                <BilibiliListeningPlayer key={remoteVideo.original_url} source={remoteVideo} onError={reportPlaybackError} />
              ) : localMedia?.kind === 'video' && !playbackError ? (
                <video
                  key={localUrl}
                  src={localUrl}
                  aria-label={localMedia.name}
                  className="absolute inset-0 size-full bg-black object-contain"
                  controls
                  playsInline
                  preload="metadata"
                  onError={reportPlaybackError}
                />
              ) : (
                <p className="p-4 text-center text-sm text-slate-200" role="alert">
                  {t(audio ? 'languageLearning.listening.audioError' : 'languageLearning.listening.videoError')}
                </p>
              )}
            </div>
          </section>

          <section className="flex min-h-0 min-w-0 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-sm" aria-labelledby="listening-captions-heading">
            <div className="flex min-h-12 shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-1">
              <h2 id="listening-captions-heading" className="flex items-center gap-2 text-sm font-semibold">
                <Captions size={17} aria-hidden className="shrink-0 text-muted-foreground" />
                {t('languageLearning.listening.captions')}
              </h2>
              <input ref={captionInput} type="file" accept=".vtt,.srt" hidden onChange={selectCaptionFile} />
              <button
                type="button"
                className={pageActionClass('secondary')}
                disabled={readingCaptions}
                onClick={() => captionInput.current?.click()}
              >
                {t(readingCaptions ? 'languageLearning.listening.importing' : 'languageLearning.listening.importCaptions')}
              </button>
            </div>
            {importedTrack && (
              <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border px-4 py-1">
                <p className="min-w-0 truncate text-xs text-muted-foreground" title={importedTrack.name}>
                  {importedTrack.name}
                </p>
                <button type="button" className={pageActionClass('secondary')} onClick={removeCaptionFile}>
                  {t('Remove')}
                </button>
              </div>
            )}
            {captionImport?.status === 'error' && (
              <p role="alert" className="shrink-0 px-4 pt-3 text-sm text-destructive">
                {t('languageLearning.listening.invalidCaptionFile')}
              </p>
            )}
            {captionRows.length === 0 ? (
              <p role="status" className="px-4 py-6 text-sm text-muted-foreground">
                {t(remoteVideo && !currentCaptions
                  ? 'languageLearning.listening.loadingCaptions'
                  : currentCaptions && !currentCaptions.captions
                    ? 'languageLearning.listening.captionError'
                    : audio
                      ? 'languageLearning.listening.noAudioCaptions'
                      : 'languageLearning.listening.noCaptions')}
              </p>
            ) : (
              <ol
                className={`${styles.captions} divide-y divide-border overflow-y-auto px-4 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring`}
                lang={importedTrack ? undefined : currentCaptions?.captions?.language || undefined}
                tabIndex={0}
              >
                {captionRows.map(({ start_seconds: start, text }, index) => (
                  <li key={index} className="grid grid-cols-[3.75rem_minmax(0,1fr)] gap-3 py-3.5 text-lg leading-7">
                    <span className="text-xs leading-7 text-muted-foreground tabular-nums">{formatCueTime(start)}</span>
                    <span className="whitespace-pre-line break-words">{text}</span>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>
      )}
    </FeaturePage>
  )
}
