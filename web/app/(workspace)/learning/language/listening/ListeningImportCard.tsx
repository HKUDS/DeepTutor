'use client'

import {
  AlertCircle,
  ArrowRight,
  AudioLines,
  Film,
  Headphones,
  Languages,
  Link2,
  Loader2,
  Repeat1,
  Upload,
} from 'lucide-react'
import { useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { pageActionClass } from '@/components/layout/FeaturePage'
import {
  audioFileAccept,
  detectLinkSource,
  videoFileAccept,
  type DetectedLinkSource,
} from './media'

const SOURCE_BADGE: Record<Exclude<DetectedLinkSource, null>, { labelKey: string; className: string }> = {
  youtube: {
    labelKey: 'languageLearning.listening.sourceYoutube',
    className: 'bg-rose-500/10 text-rose-700 dark:text-rose-400',
  },
  bilibili: {
    labelKey: 'languageLearning.listening.sourceBilibili',
    className: 'bg-sky-500/10 text-sky-700 dark:text-sky-400',
  },
  audio: {
    labelKey: 'languageLearning.listening.sourceAudioLink',
    className: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
  },
}

const FEATURE_HIGHLIGHTS = [
  {
    icon: Repeat1,
    titleKey: 'languageLearning.listening.featureRepeatTitle',
    descKey: 'languageLearning.listening.featureRepeatDesc',
  },
  {
    icon: Languages,
    titleKey: 'languageLearning.listening.featureTranslateTitle',
    descKey: 'languageLearning.listening.featureTranslateDesc',
  },
  {
    icon: AudioLines,
    titleKey: 'languageLearning.listening.featureSpeechTitle',
    descKey: 'languageLearning.listening.featureSpeechDesc',
  },
] as const

export function ListeningImportCard({
  url,
  onUrlChange,
  importing,
  importError,
  onImportLink,
  onSelectFile,
  onDropFile,
  className = '',
}: {
  url: string
  onUrlChange: (value: string) => void
  importing: boolean
  importError: string
  onImportLink: (event: FormEvent<HTMLFormElement>) => void
  onSelectFile: (event: ChangeEvent<HTMLInputElement>, kind: 'audio' | 'video') => void
  onDropFile: (file: File) => void
  className?: string
}) {
  const { t } = useTranslation()
  const audioInput = useRef<HTMLInputElement>(null)
  const videoInput = useRef<HTMLInputElement>(null)
  const dragDepth = useRef(0)
  const [dragging, setDragging] = useState(false)

  const detectedSource = detectLinkSource(url)
  const sourceBadge = detectedSource ? SOURCE_BADGE[detectedSource] : null

  function handleDragEnter(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    if (importing) return
    dragDepth.current += 1
    setDragging(true)
  }

  function handleDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    if (!importing) event.dataTransfer.dropEffect = 'copy'
  }

  function handleDragLeave(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    dragDepth.current = Math.max(0, dragDepth.current - 1)
    if (dragDepth.current === 0) setDragging(false)
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    dragDepth.current = 0
    setDragging(false)
    if (importing) return
    const file = event.dataTransfer.files?.[0]
    if (file) onDropFile(file)
  }

  return (
    <section
      aria-labelledby="listening-import-heading"
      className={className}
    >
      <div className="mb-6 flex flex-col items-center text-center">
        <span className="mb-3 inline-flex h-12 w-12 items-center justify-center rounded-2xl bg-sky-500/10 text-sky-700 dark:text-sky-400">
          <Headphones size={24} strokeWidth={1.7} aria-hidden />
        </span>
        <h2 id="listening-import-heading" className="text-xl font-semibold tracking-tight text-foreground sm:text-2xl">
          {t('languageLearning.listening.importMedia')}
        </h2>
        <p className="mt-1.5 max-w-lg text-sm leading-relaxed text-muted-foreground">
          {t('languageLearning.listening.importSubtitle')}
        </p>
      </div>

      <div className="rounded-2xl border border-border bg-card p-5 shadow-sm sm:p-7">
        <form onSubmit={onImportLink}>
          <label htmlFor="listening-media-link" className="sr-only">
            {t('languageLearning.listening.mediaLink')}
          </label>
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-background p-1.5 pl-3 transition-colors focus-within:border-primary/50 focus-within:ring-2 focus-within:ring-ring/20">
            <span className="flex shrink-0 items-center text-muted-foreground" aria-hidden>
              <Link2 size={16} />
            </span>
            {sourceBadge && (
              <span className={`shrink-0 rounded-md px-2 py-0.5 text-xs font-medium ${sourceBadge.className}`}>
                {t(sourceBadge.labelKey)}
              </span>
            )}
            <input
              id="listening-media-link"
              type="url"
              value={url}
              maxLength={2048}
              disabled={importing}
              placeholder={t('languageLearning.listening.linkPlaceholder')}
              onChange={event => onUrlChange(event.target.value)}
              className="min-h-10 min-w-0 flex-[1_1_14rem] bg-transparent text-sm text-foreground placeholder:text-muted-foreground focus:outline-none disabled:opacity-60"
            />
            <button
              type="submit"
              disabled={importing || !url.trim()}
              className={`${pageActionClass()} min-h-10 rounded-lg px-4`}
            >
              {importing ? (
                <Loader2 size={15} aria-hidden className="animate-spin" />
              ) : (
                <ArrowRight size={15} aria-hidden />
              )}
              {t(importing ? 'languageLearning.listening.importing' : 'languageLearning.listening.importLink')}
            </button>
          </div>
          <p className="mt-2 px-1 text-xs text-muted-foreground">
            {t('languageLearning.listening.supportedSources')}
          </p>
        </form>

        <div className="my-5 flex items-center gap-3" aria-hidden="true">
          <span className="h-px flex-1 bg-border" />
          <span className="text-xs text-muted-foreground">
            {t('languageLearning.listening.orUploadLocal')}
          </span>
          <span className="h-px flex-1 bg-border" />
        </div>

        <input
          ref={audioInput}
          type="file"
          accept={audioFileAccept}
          hidden
          onChange={event => onSelectFile(event, 'audio')}
        />
        <input
          ref={videoInput}
          type="file"
          accept={videoFileAccept}
          hidden
          onChange={event => onSelectFile(event, 'video')}
        />

        <div
          data-dragging={dragging ? 'true' : 'false'}
          onDragEnter={handleDragEnter}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`flex flex-col items-center justify-center rounded-xl border border-dashed px-4 py-6 text-center transition-colors ${
            dragging
              ? 'border-primary bg-primary/5'
              : 'border-border bg-muted/25 hover:border-primary/40'
          }`}
        >
          <span
            className={`mb-3 inline-flex h-10 w-10 items-center justify-center rounded-full transition-colors ${
              dragging
                ? 'bg-primary/15 text-primary'
                : 'bg-background text-muted-foreground shadow-xs ring-1 ring-border'
            }`}
            aria-hidden
          >
            <Upload size={18} strokeWidth={1.75} />
          </span>
          <p className="text-sm font-medium text-foreground">
            {t(dragging ? 'languageLearning.listening.dropActive' : 'languageLearning.listening.dropPrompt')}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            {t('languageLearning.listening.supportedFormats')}
          </p>
          <div className="mt-4 flex flex-wrap items-center justify-center gap-2.5">
            <button
              type="button"
              disabled={importing}
              className={pageActionClass('secondary')}
              onClick={() => audioInput.current?.click()}
            >
              <Headphones size={15} aria-hidden />
              {t('languageLearning.listening.chooseAudio')}
            </button>
            <button
              type="button"
              disabled={importing}
              className={pageActionClass('secondary')}
              onClick={() => videoInput.current?.click()}
            >
              <Film size={15} aria-hidden />
              {t('languageLearning.listening.chooseVideo')}
            </button>
          </div>
        </div>

        {importError && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2.5 rounded-xl border border-destructive/25 bg-destructive/8 px-3.5 py-2.5 text-sm text-destructive"
          >
            <AlertCircle size={16} aria-hidden className="mt-0.5 shrink-0" />
            <span>{t(importError)}</span>
          </div>
        )}
      </div>

      <ul className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
        {FEATURE_HIGHLIGHTS.map(({ icon: Icon, titleKey, descKey }) => (
          <li
            key={titleKey}
            className="flex items-start gap-3 rounded-xl border border-border/70 bg-card/70 px-3.5 py-3"
          >
            <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
              <Icon size={14} strokeWidth={1.8} aria-hidden />
            </span>
            <div className="min-w-0">
              <p className="text-xs font-semibold text-foreground">{t(titleKey)}</p>
              <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{t(descKey)}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}
