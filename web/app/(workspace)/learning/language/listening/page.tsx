'use client'

import Link from 'next/link'
import { ArrowLeft, Captions, ExternalLink, Film, FolderOpen } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { FeaturePage, PageHeader, pageActionClass } from '@/components/layout/FeaturePage'
import { LANGUAGE_HOME } from '@/lib/learning-routes'
import { ApiError } from '@/shared/api/errors'
import { BilibiliListeningPlayer } from './BilibiliListeningPlayer'
import { YouTubeListeningPlayer } from './YouTubeListeningPlayer'
import { formatCueTime, loadListeningCaptions, resolveListeningLink, type ListeningCaptions, type ListeningSource } from './media'
import styles from './listening.module.css'

type LocalVideo = { provider: 'local'; name: string; url: string }

export default function ListeningPage() {
  const { t } = useTranslation()
  const fileInput = useRef<HTMLInputElement>(null)
  const importRequest = useRef<AbortController | null>(null)
  const [video, setVideo] = useState<LocalVideo | ListeningSource | null>(null)
  const [failedVideo, setFailedVideo] = useState<typeof video>(null)
  const [changingVideo, setChangingVideo] = useState(false)
  const [url, setUrl] = useState('')
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState('')
  const [captionResult, setCaptionResult] = useState<{
    source: ListeningSource
    captions: ListeningCaptions | null
  } | null>(null)
  const remoteVideo = video && video.provider !== 'local' ? video : null
  const localVideo = video?.provider === 'local' ? video : null
  const playbackError = video !== null && failedVideo === video
  const reportPlaybackError = useCallback(() => setFailedVideo(video), [video])
  const currentCaptions = remoteVideo && captionResult?.source === remoteVideo ? captionResult : null

  useEffect(() => {
    if (!localVideo) return
    return () => URL.revokeObjectURL(localVideo.url)
  }, [localVideo])

  useEffect(() => () => importRequest.current?.abort(), [])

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
    importRequest.current?.abort()
    importRequest.current = null
    setImporting(false)
    setImportError('')
    setChangingVideo(false)
    setUrl('')
  }

  function selectVideo(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (!file) return

    closeImport()
    setVideo({ provider: 'local', name: file.name, url: URL.createObjectURL(file) })
  }

  async function importLink(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!url.trim() || importing) return
    importRequest.current?.abort()
    const request = new AbortController()
    importRequest.current = request
    setImporting(true)
    setImportError('')
    try {
      const source = await resolveListeningLink(url.trim(), request.signal)
      if (!request.signal.aborted) {
        setVideo(source)
        setChangingVideo(false)
        setUrl('')
      }
    } catch (error) {
      if (!request.signal.aborted) {
        setImportError(error instanceof ApiError && error.status === 400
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

  const showImport = !video || changingVideo
  const captionRows = currentCaptions?.captions?.cues ?? []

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
      <input ref={fileInput} type="file" accept="video/*,.mp4,.webm,.mov" hidden onChange={selectVideo} />
      {showImport && (
        <section
          aria-labelledby="listening-import-heading"
          className={`${video ? 'mb-3' : styles.firstImport} rounded-2xl border border-border bg-card p-4 shadow-sm sm:p-6`}
        >
          <h2 id="listening-import-heading" className="mb-4 text-lg font-semibold">
            {t(video ? 'languageLearning.listening.changeVideo' : 'languageLearning.listening.importVideo')}
          </h2>
          <form className="flex flex-wrap items-stretch gap-2" onSubmit={importLink}>
            <label htmlFor="listening-video-link" className="sr-only">{t('languageLearning.listening.videoLink')}</label>
            <input
              id="listening-video-link"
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
            {importError && (
              <p role="alert" className="w-full text-sm text-destructive">{t(importError)}</p>
            )}
          </form>
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
            <button type="button" className={pageActionClass('secondary')} onClick={() => fileInput.current?.click()}>
              <FolderOpen size={15} aria-hidden />
              {t('languageLearning.listening.chooseVideo')}
            </button>
            {video && (
              <button type="button" className={pageActionClass('secondary')} onClick={closeImport}>
                {t('Cancel')}
              </button>
            )}
          </div>
        </section>
      )}
      {video && (
        <div className={styles.layout}>
          <section className="flex min-w-0 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-sm" aria-labelledby="listening-video-heading">
            <div className="flex min-h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
              <h2 id="listening-video-heading" className="flex items-center gap-2 text-sm font-semibold">
                <Film size={17} aria-hidden className="shrink-0 text-muted-foreground" />
                {t('languageLearning.listening.player')}
              </h2>
              <div className="flex flex-wrap justify-end gap-2 py-1">
                {!showImport && (
                  <button
                    type="button"
                    className={pageActionClass('secondary')}
                    onClick={() => setChangingVideo(true)}
                  >
                    {t('languageLearning.listening.changeVideo')}
                  </button>
                )}
                {remoteVideo && (
                  <a href={remoteVideo.original_url} target="_blank" rel="noopener noreferrer" className={pageActionClass('secondary')}>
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
            <div className={`${styles.stage} relative flex min-h-48 items-center justify-center overflow-hidden bg-slate-950 text-white`}>
              {remoteVideo?.provider === 'youtube' ? (
                <YouTubeListeningPlayer key={remoteVideo.original_url} source={remoteVideo} onError={reportPlaybackError} />
              ) : remoteVideo?.provider === 'bilibili' ? (
                <BilibiliListeningPlayer key={remoteVideo.original_url} source={remoteVideo} onError={reportPlaybackError} />
              ) : localVideo && !playbackError ? (
                <video
                  key={localVideo.url}
                  src={localVideo.url}
                  aria-label={localVideo.name}
                  className="absolute inset-0 size-full bg-black object-contain"
                  controls
                  playsInline
                  preload="metadata"
                  onError={reportPlaybackError}
                />
              ) : (
                <p className="p-4 text-center text-sm text-slate-200" role="alert">{t('languageLearning.listening.videoError')}</p>
              )}
            </div>
          </section>

          <section className="flex min-h-0 min-w-0 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-sm" aria-labelledby="listening-captions-heading">
            <div className="flex min-h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
              <h2 id="listening-captions-heading" className="flex items-center gap-2 text-sm font-semibold">
                <Captions size={17} aria-hidden className="shrink-0 text-muted-foreground" />
                {t('languageLearning.listening.captions')}
              </h2>
            </div>
            {captionRows.length === 0 ? (
              <p role="status" className="px-4 py-6 text-sm text-muted-foreground">
                {t(remoteVideo && !currentCaptions
                  ? 'languageLearning.listening.loadingCaptions'
                  : currentCaptions && !currentCaptions.captions
                    ? 'languageLearning.listening.captionError'
                    : 'languageLearning.listening.noCaptions')}
              </p>
            ) : (
              <ol
                className={`${styles.captions} divide-y divide-border overflow-y-auto px-4 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring`}
                lang={currentCaptions?.captions?.language || undefined}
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
