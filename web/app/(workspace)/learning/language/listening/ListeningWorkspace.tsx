'use client'

import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { ArrowLeft, Check, Clock, Ellipsis, ExternalLink, Eye, EyeOff, Languages, Loader2, Repeat1, Sparkles } from 'lucide-react'
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { FeaturePage, PageHeader, pageActionClass } from '@/components/layout/FeaturePage'
import { LANGUAGE_HOME, listeningRoute } from '@/lib/learning-routes'
import { randomUuid } from '@/lib/random-uuid'
import { getSessionOrganization } from '@/lib/session-api'
import { notifySessionsChanged, subscribeSessionChanges } from '@/lib/session-events'
import { scopedUrl } from '@/lib/workspace-scope'
import { ApiError } from '@/shared/api/errors'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import { useCaptionNavigation } from './CaptionNavigation'
import { CaptionOffsetEditor } from './CaptionOffsetEditor'
import { CaptionRangeEditor, type CaptionRangeDraft, type CaptionRangeEndpoint } from './CaptionRangeEditor'
import { ListeningCaptionList, type CaptionHiddenMode } from './ListeningCaptionList'
import { ListeningImportCard } from './ListeningImportCard'
import { ListeningPlayer } from './ListeningPlayer'
import type { ListeningPlayback, ReportListeningPlayback } from './ListeningPlaybackControls'
import { ListeningShortcutsPopover } from './ListeningShortcutsPopover'
import { useListeningShortcuts } from './useListeningShortcuts'
import { isPredominantlyChinese, readCaptionFile, splitCaptionTranslation } from './caption-file'
import { captionRangeTimes, formatCaptionOffset, normalizeCaptionOffset, shiftCaptionCues } from './caption-timing'
import {
  analyzeListeningSpeech,
  cancelListeningTranscription,
  cancelListeningTranslations,
  createListeningSession,
  detectLocalMediaKind,
  listeningFileUrl,
  loadListeningCaptionTrack,
  loadListeningCaptions,
  loadListeningSpeechAnalyses,
  loadListeningTranscriptionStatus,
  loadListeningTranslations,
  normalizeSpeechSentence,
  PLAYBACK_RANGE_MARKERS,
  removeListeningCaptionTrack,
  saveListeningCaptionTrack,
  streamListeningTranscription,
  streamListeningTranslations,
  subscribeListeningTranscription,
  subscribeListeningTranslations,
  type ListeningCaptions,
  type ListeningCaptionTrack,
  type ListeningImport,
  type ListeningMedia,
  type ListeningSource,
  type ListeningSpeechAnalysis,
  type ListeningTranscriptionStage,
  type ListeningTranscriptionStreamEvent,
  type ListeningTranslationStreamEvent,
} from './media'
import styles from './listening.module.css'
import { useListeningLoop } from './useListeningLoop'

const OFFSET_SAVE_DELAY_MS = 400

type CaptionImport = {
  sessionId: string
  status: 'importing' | 'removing' | 'ready' | 'load-error' | 'invalid-file' | 'save-error'
  track?: ListeningCaptionTrack
}

const CAPTION_HIDDEN_OPTIONS: ReadonlyArray<{ mode: CaptionHiddenMode; labelKey: string }> = [
  { mode: 'none', labelKey: 'languageLearning.listening.showAllCaptions' },
  { mode: 'original', labelKey: 'languageLearning.listening.hideOriginalCaptions' },
  { mode: 'translation', labelKey: 'languageLearning.listening.hideTranslationCaptions' },
  { mode: 'all', labelKey: 'languageLearning.listening.hideAllCaptions' },
]

function CaptionVisibilityMenu({
  mode,
  label,
  onChange,
  onQuickToggle,
}: {
  mode: CaptionHiddenMode
  label: string
  onChange: (next: CaptionHiddenMode) => void
  onQuickToggle: () => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const closeTimer = useRef<number | null>(null)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const isHidden = mode !== 'none'

  useEffect(() => () => {
    if (closeTimer.current !== null) window.clearTimeout(closeTimer.current)
  }, [])

  function openMenu() {
    if (closeTimer.current !== null) {
      window.clearTimeout(closeTimer.current)
      closeTimer.current = null
    }
    setOpen(true)
  }

  function scheduleClose() {
    if (closeTimer.current !== null) window.clearTimeout(closeTimer.current)
    closeTimer.current = window.setTimeout(() => {
      closeTimer.current = null
      setOpen(false)
    }, 120)
  }

  return (
    <div
      ref={rootRef}
      className="relative"
      onMouseEnter={openMenu}
      onMouseLeave={scheduleClose}
      onFocus={openMenu}
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) {
          if (closeTimer.current !== null) {
            window.clearTimeout(closeTimer.current)
            closeTimer.current = null
          }
          setOpen(false)
        }
      }}
    >
      <Button
        ref={triggerRef}
        variant="ghost"
        size="sm"
        className={`w-9 px-0 aria-expanded:bg-muted${isHidden ? ' bg-primary/10 text-primary hover:bg-primary/15' : ''}`}
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => {
          onQuickToggle()
          setOpen(false)
        }}
      >
        {isHidden ? <EyeOff size={17} aria-hidden /> : <Eye size={17} aria-hidden />}
      </Button>
      {open && (
        <div
          role="menu"
          aria-label={t('languageLearning.listening.captionVisibility')}
          className="dt-popover left-0 right-auto w-36"
        >
          {CAPTION_HIDDEN_OPTIONS.map(option => {
            const selected = mode === option.mode
            return (
              <button
                key={option.mode}
                type="button"
                role="menuitemradio"
                aria-checked={selected}
                tabIndex={-1}
                className="dt-menu-item justify-between"
                onClick={() => {
                  onChange(option.mode)
                  setOpen(false)
                  triggerRef.current?.focus()
                }}
              >
                <span>{t(option.labelKey)}</span>
                {selected && <Check size={14} aria-hidden className="shrink-0 text-primary" />}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

function ListeningSourceMenu({ url }: { url: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const label = t('More actions')

  return (
    <div
      ref={rootRef}
      className="relative"
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
    >
      <button
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        className="grid size-9 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
        onClick={() => setOpen(value => !value)}
      >
        <Ellipsis size={18} aria-hidden />
      </button>
      {open && (
        <div role="menu" aria-label={label} className="dt-popover w-48">
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            role="menuitem"
            tabIndex={-1}
            className="dt-menu-item"
            onClick={() => {
              setOpen(false)
              rootRef.current?.querySelector('button')?.focus()
            }}
          >
            <ExternalLink size={15} aria-hidden />
            {t('languageLearning.listening.openOriginal')}
          </a>
        </div>
      )}
    </div>
  )
}

function ImportedCaptionBar({
  name,
  pendingLabel,
  transcribingLabel,
  onCancelTranscribe,
  onRegenerate,
  onReplace,
  onRemove,
}: {
  name: string
  pendingLabel: string
  transcribingLabel?: string
  onCancelTranscribe?: () => void
  onRegenerate?: () => void
  onReplace: () => void
  onRemove: () => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const label = t('languageLearning.listening.captionActions')
  const replaceLabel = t('languageLearning.listening.replaceCaptions')
  const extensionIndex = name.lastIndexOf('.')
  const busy = Boolean(pendingLabel || transcribingLabel)

  return (
    <div className="ml-auto flex items-center justify-end gap-2">
      {transcribingLabel ? (
        <div className="flex items-center gap-1.5" role="status">
          <Loader2 size={15} aria-hidden className="shrink-0 animate-spin text-primary" />
          <span className="text-xs text-muted-foreground tabular-nums">{transcribingLabel}</span>
          {onCancelTranscribe && (
            <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={onCancelTranscribe}>
              {t('Cancel')}
            </Button>
          )}
        </div>
      ) : pendingLabel ? (
        <>
          <Loader2 size={15} aria-hidden className="shrink-0 animate-spin text-muted-foreground" />
          <span className="sr-only" role="status">{pendingLabel}</span>
        </>
      ) : null}
      <div
        ref={rootRef}
        className="relative shrink-0"
        onBlur={event => {
          if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
        }}
      >
        <Button
          ref={triggerRef}
          variant="ghost"
          size="sm"
          className="w-9 px-0"
          aria-label={label}
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen(value => !value)}
        >
          <Ellipsis size={18} aria-hidden />
        </Button>
        {open && (
          <div
            role="menu"
            aria-label={label}
            aria-describedby="listening-caption-filename"
            className={`dt-popover ${styles.captionMenu}`}
          >
            <p id="listening-caption-filename" className="dt-menu-label flex" title={name}>
              <span className="sr-only">{name}</span>
              <span aria-hidden className="min-w-0 truncate">{name.slice(0, extensionIndex)}</span>
              <span aria-hidden className="shrink-0">{name.slice(extensionIndex)}</span>
            </p>
            <div role="separator" className="dt-menu-divider" />
            {onRegenerate && (
              <button
                type="button"
                role="menuitem"
                tabIndex={-1}
                aria-disabled={busy}
                className="dt-menu-item aria-disabled:opacity-50"
                onClick={() => {
                  if (busy) return
                  setOpen(false)
                  triggerRef.current?.focus()
                  onRegenerate()
                }}
              >
                <Sparkles size={15} aria-hidden className="shrink-0" />
                <span>{t('languageLearning.listening.regenerateCaptions')}</span>
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              aria-label={replaceLabel}
              aria-describedby="listening-replacement-formats"
              aria-disabled={busy}
              className="dt-menu-item aria-disabled:opacity-50"
              onClick={() => {
                if (busy) return
                setOpen(false)
                triggerRef.current?.focus()
                onReplace()
              }}
            >
              <span className="grid gap-0.5">
                <span>{replaceLabel}</span>
                <span id="listening-replacement-formats" className="text-xs text-muted-foreground">
                  {t('languageLearning.listening.captionFormats')}
                </span>
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              aria-disabled={busy}
              className="dt-menu-item aria-disabled:opacity-50"
              onClick={() => {
                if (busy) return
                setOpen(false)
                triggerRef.current?.focus()
                onRemove()
              }}
            >
              {t('languageLearning.listening.removeCaptions')}
            </button>
          </div>
        )}
      </div>
    </div>
  )
}

export function ListeningWorkspace({ sessionId }: { sessionId?: string }) {
  const { t, i18n } = useTranslation()
  const router = useRouter()
  const captionInput = useRef<HTMLInputElement>(null)
  const rangeTrigger = useRef<HTMLButtonElement>(null)
  const offsetTrigger = useRef<HTMLButtonElement>(null)
  const rangeEditorId = useId()
  const offsetEditorId = useId()
  const focusCaptionImport = useRef(false)
  const importRequest = useRef<AbortController | null>(null)
  const retryImport = useRef<{ key: string; requestId: string } | null>(null)
  const captionRequest = useRef<AbortController | null>(null)
  const offsetSaveTimer = useRef<number | null>(null)
  const offsetSaveRequest = useRef<AbortController | null>(null)
  const speechRequests = useRef<Map<string, AbortController>>(new Map())
  const translationRequest = useRef<AbortController | null>(null)
  const transcriptionRequest = useRef<AbortController | null>(null)
  const [session, setSession] = useState<{ id: string; media: ListeningMedia; title?: string } | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [failedMedia, setFailedMedia] = useState<ListeningMedia | null>(null)
  const [playbackState, setPlaybackState] = useState<{ media: ListeningMedia; playback: ListeningPlayback } | null>(null)
  const [url, setUrl] = useState('')
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState('')
  const [captionResult, setCaptionResult] = useState<{
    source: ListeningSource
    captions: ListeningCaptions | null
  } | null>(null)
  const [captionImport, setCaptionImport] = useState<CaptionImport | null>(null)
  const [captionHiddenMode, setCaptionHiddenMode] = useState<CaptionHiddenMode>('none')
  const [rangeDraft, setRangeDraft] = useState<CaptionRangeDraft | null>(null)
  const [offsetEditorOpen, setOffsetEditorOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)
  const [remoteCaptionOffset, setRemoteCaptionOffset] = useState<{ source: ListeningSource; offset: number } | null>(null)
  const [speechAnalyses, setSpeechAnalyses] = useState<Record<string, ListeningSpeechAnalysis>>({})
  const [expandedSpeechKeys, setExpandedSpeechKeys] = useState<Set<string>>(() => new Set())
  const [loadingSpeechKeys, setLoadingSpeechKeys] = useState<Set<string>>(() => new Set())
  const [speechErrors, setSpeechErrors] = useState<Record<string, string>>({})
  const [captionTranslations, setCaptionTranslations] = useState<Record<string, string>>({})
  const [translatingCaptions, setTranslatingCaptions] = useState(false)
  const [translationProgress, setTranslationProgress] = useState<{ completed: number; total: number } | null>(null)
  const [translationErrorKey, setTranslationErrorKey] = useState<string | null>(null)
  const [transcribingCaptions, setTranscribingCaptions] = useState(false)
  const [transcriptionProgress, setTranscriptionProgress] = useState<{
    stage: ListeningTranscriptionStage
    completed: number
    total: number
  } | null>(null)
  const [transcriptionErrorKey, setTranscriptionErrorKey] = useState<string | null>(null)
  const captionSessionId = session?.id
  const activeCaptionImport = captionImport?.sessionId === captionSessionId ? captionImport : null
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
  const reportPlaybackError = useCallback(() => setFailedMedia(media), [media])
  const playback = !playbackError && playbackState?.media === media ? playbackState.playback : null
  const reportPlayback = useCallback<ReportListeningPlayback>((controller, playing, rates, ended) => {
    if (!media) return
    const length = controller.duration()
    const duration = Number.isFinite(length) && length > 0 ? length : 0
    const time = Math.max(0, Math.min(controller.currentTime(), duration || Infinity))
    const rate = controller.playbackRate()
    setPlaybackState(previous => {
      const lastPlayback = previous?.playback
      if (previous?.media === media && lastPlayback?.controller === controller &&
          lastPlayback.time === time && lastPlayback.duration === duration && lastPlayback.playing === playing &&
          lastPlayback.rate === rate && lastPlayback.rates === rates && lastPlayback.ended === ended) return previous
      return { media, playback: { controller, time, duration, playing, ended, rate, rates } }
    })
  }, [media])
  const currentCaptions = remoteVideo && captionResult?.source === remoteVideo ? captionResult : null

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
            : { id: sessionId, media: savedMedia, title })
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

  useEffect(() => {
    if (!captionSessionId) return
    const request = new AbortController()
    void loadListeningCaptionTrack(captionSessionId, request.signal).then(
      (track) => {
        if (!request.signal.aborted) {
          setCaptionImport({ sessionId: captionSessionId, status: 'ready', track: track ?? undefined })
        }
      },
      () => {
        if (!request.signal.aborted) {
          setCaptionImport({ sessionId: captionSessionId, status: 'load-error' })
        }
      },
    )
    return () => {
      request.abort()
      captionRequest.current?.abort()
      captionRequest.current = null
      if (offsetSaveTimer.current !== null) {
        window.clearTimeout(offsetSaveTimer.current)
        offsetSaveTimer.current = null
      }
      offsetSaveRequest.current?.abort()
      offsetSaveRequest.current = null
    }
  }, [captionSessionId])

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

  function cancelPendingOffsetSave() {
    if (offsetSaveTimer.current !== null) {
      window.clearTimeout(offsetSaveTimer.current)
      offsetSaveTimer.current = null
    }
    offsetSaveRequest.current?.abort()
    offsetSaveRequest.current = null
  }

  function updateCaptionOffset(nextOffset: number) {
    const normalized = normalizeCaptionOffset(nextOffset)
    if (importedTrack && captionSessionId) {
      if (captionRequest.current) return
      const updatedTrack: ListeningCaptionTrack = { ...importedTrack, offset_seconds: normalized }
      setCaptionImport({ sessionId: captionSessionId, status: 'ready', track: updatedTrack })
      cancelPendingOffsetSave()
      offsetSaveTimer.current = window.setTimeout(() => {
        offsetSaveTimer.current = null
        const request = new AbortController()
        offsetSaveRequest.current = request
        void saveListeningCaptionTrack(captionSessionId, updatedTrack, request.signal).catch(() => {
          if (!request.signal.aborted) {
            setCaptionImport(current => current?.sessionId === captionSessionId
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
  }

  function selectCaptionFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (file) void changeCaptionFile(file)
  }

  async function changeCaptionFile(file?: File) {
    if (!captionSessionId || !activeCaptionImport || captionRequest.current) return
    cancelPendingOffsetSave()
    const request = new AbortController()
    captionRequest.current = request
    setCaptionImport({ ...activeCaptionImport, status: file ? 'importing' : 'removing' })
    let errorStatus: CaptionImport['status'] = 'invalid-file'
    try {
      const track = file ? { name: file.name, cues: await readCaptionFile(file), offset_seconds: 0 } : undefined
      if (request.signal.aborted) return
      errorStatus = 'save-error'
      if (track) await saveListeningCaptionTrack(captionSessionId, track, request.signal)
      else await removeListeningCaptionTrack(captionSessionId, request.signal)
      if (request.signal.aborted) return
      if (!track) {
        focusCaptionImport.current = true
        setOffsetEditorOpen(false)
      }
      for (const controller of speechRequests.current.values()) controller.abort()
      speechRequests.current.clear()
      setSpeechAnalyses({})
      setExpandedSpeechKeys(new Set())
      setLoadingSpeechKeys(new Set())
      setSpeechErrors({})
      translationRequest.current?.abort()
      translationRequest.current = null
      setCaptionTranslations({})
      setTranslatingCaptions(false)
      setTranslationProgress(null)
      setTranslationErrorKey(null)
      setCaptionImport({ sessionId: captionSessionId, status: 'ready', track })
    } catch {
      if (!request.signal.aborted) {
        setCaptionImport({ ...activeCaptionImport, status: errorStatus })
      }
    } finally {
      if (captionRequest.current === request) captionRequest.current = null
    }
  }

  function selectFile(event: ChangeEvent<HTMLInputElement>, kind: 'audio' | 'video') {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (file) void importMedia({ file, kind })
  }

  function dropFile(file: File) {
    const kind = detectLocalMediaKind(file)
    if (!kind) {
      setImportError('languageLearning.listening.invalidMediaFile')
      return
    }
    void importMedia({ file, kind })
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
  }

  const openingSession = Boolean(sessionId && !session && !loadError)
  const showImport = !openingSession && !media
  const title = session?.title?.trim() || (media && ('name' in media ? media.name : media.video_id))
  const importedTrack = activeCaptionImport?.track
  const captionCues = importedTrack?.cues ?? currentCaptions?.captions?.cues
  const captionOffset = importedTrack
    ? normalizeCaptionOffset(importedTrack.offset_seconds ?? 0)
    : remoteVideo && remoteCaptionOffset?.source === remoteVideo
      ? remoteCaptionOffset.offset
      : 0
  const sortedCaptionCues = useMemo(() => [...(captionCues ?? [])].sort((a, b) => a.start_seconds - b.start_seconds), [captionCues])
  const captionRows = useMemo(() => shiftCaptionCues(sortedCaptionCues, captionOffset), [sortedCaptionCues, captionOffset])
  const {
    loopIndex, rangeLoop, canLoop, toggleLoop, startRangeLoop, stopRangeLoop, seek, onNativeSeek,
    skipGaps, canSkipGaps, toggleSkipGaps,
  } = useListeningLoop(captionRows, playback)
  const rangeEditor = playback && rangeDraft?.cues === captionRows ? rangeDraft : null
  const showRangeBar = Boolean(playback && (rangeEditor || rangeLoop))
  const duration = playback?.duration ?? 0
  const rangeLabel = t('languageLearning.listening.rangeRepeat')
  const offsetLabel = t('languageLearning.listening.captionOffset')

  function closeRangeEditor() {
    setRangeDraft(null)
    rangeTrigger.current?.focus()
  }

  const closeOffsetEditor = useCallback(() => {
    setOffsetEditorOpen(false)
  }, [])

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
  const loopActive = loopIndex !== undefined
  const loopLabel = t('languageLearning.listening.loopCurrentCaption')
  const hasCaptions = captionRows.length > 0
  const captionNavigationSource = useMemo(
    () => (hasCaptions ? { cues: captionRows, loopIndex, onSeek: (time: number) => seek(time, { exitCaptionLoop: true }) } : undefined),
    [captionRows, hasCaptions, loopIndex, seek],
  )
  const captionNavigation = useCaptionNavigation(captionNavigationSource, playback)

  const setRangeEndpointByShortcut = useCallback((endpoint: CaptionRangeEndpoint, index: number) => {
    if (!playback || !captionRows[index]) return
    setOffsetEditorOpen(false)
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
  }, [captionRows, duration, playback, rangeEditor, rangeLoop, startRangeLoop])

  const cancelRangeByShortcut = useCallback(() => {
    if (rangeEditor) {
      setRangeDraft(null)
      return
    }
    if (rangeLoop) {
      stopRangeLoop()
    }
  }, [rangeEditor, rangeLoop, stopRangeLoop])

  const toggleCaptionsVisibility = useCallback(() => {
    setCaptionHiddenMode(mode => mode === 'none' ? 'all' : 'none')
  }, [])

  const toggleShortcutsPopover = useCallback(() => {
    setShortcutsOpen(open => !open)
  }, [])

  const closeShortcutsPopover = useCallback(() => {
    setShortcutsOpen(false)
  }, [])

  useListeningShortcuts({
    enabled: Boolean(media),
    isBilibili: media?.provider === 'bilibili',
    playback,
    cues: captionRows,
    loopIndex,
    canLoop,
    hasRangeDraft: rangeEditor !== null,
    hasRangeLoop: rangeLoop !== null,
    offsetEditorOpen,
    shortcutsOpen,
    captionNavigation,
    onSeek: seek,
    onToggleLoop: toggleLoop,
    onToggleCaptions: toggleCaptionsVisibility,
    onSetRangeEndpoint: setRangeEndpointByShortcut,
    onCancelRange: cancelRangeByShortcut,
    onToggleShortcuts: toggleShortcutsPopover,
    onCloseShortcuts: closeShortcutsPopover,
  })

  useEffect(() => {
    for (const controller of speechRequests.current.values()) controller.abort()
    speechRequests.current.clear()
    setSpeechAnalyses({})
    setExpandedSpeechKeys(new Set())
    setLoadingSpeechKeys(new Set())
    setSpeechErrors({})
    translationRequest.current?.abort()
    translationRequest.current = null
    setCaptionTranslations({})
    setTranslatingCaptions(false)
    setTranslationProgress(null)
    setTranslationErrorKey(null)
    transcriptionRequest.current?.abort()
    transcriptionRequest.current = null
    setTranscribingCaptions(false)
    setTranscriptionProgress(null)
    setTranscriptionErrorKey(null)
  }, [captionSessionId])

  useEffect(() => () => {
    translationRequest.current?.abort()
    translationRequest.current = null
  }, [])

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
      if (translationRequest.current === controller) {
        translationRequest.current = null
      }
      if (finishedCleanly || controller.signal.aborted || (typeof document !== 'undefined' && document.visibilityState !== 'hidden')) {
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
    if (!captionSessionId || !hasCaptions) return
    const request = new AbortController()
    void loadListeningSpeechAnalyses(captionSessionId, request.signal).then(
      (analyses) => {
        if (!request.signal.aborted && Object.keys(analyses).length > 0) {
          setSpeechAnalyses(current => ({ ...analyses, ...current }))
        }
      },
      () => {},
    )
    syncTranslationState(captionSessionId, request.signal)

    const onVisibilityOrFocus = () => {
      if (document.visibilityState === 'visible') {
        syncTranslationState(captionSessionId, request.signal)
      }
    }
    document.addEventListener('visibilitychange', onVisibilityOrFocus)
    window.addEventListener('focus', onVisibilityOrFocus)
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityOrFocus)
      window.removeEventListener('focus', onVisibilityOrFocus)
      request.abort()
    }
  }, [captionSessionId, hasCaptions, syncTranslationState])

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
  const showTranslateButton = Boolean(captionSessionId && hasCaptions)

  const handleTranslateButtonClick = useCallback(() => {
    if (!captionSessionId || translatableSentences.length === 0) return

    if (translatingCaptions) {
      translationRequest.current?.abort()
      translationRequest.current = null
      setTranslatingCaptions(false)
      setTranslationProgress(null)
      void cancelListeningTranslations(captionSessionId).catch(() => {})
      return
    }

    if (missingTranslationCount === 0) return

    attachTranslationStream(
      (onEvent, signal) => streamListeningTranslations(
        captionSessionId,
        { sentences: translatableSentences, target_language: 'zh' },
        onEvent,
        signal,
      ),
      {
        completed: translatableSentences.length - missingTranslationCount,
        total: translatableSentences.length,
      },
    )
  }, [attachTranslationStream, captionSessionId, missingTranslationCount, translatableSentences, translatingCaptions])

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
            setCaptionImport({ sessionId: sessionIdToAttach, status: 'ready', track: event.track })
            setSpeechAnalyses({})
            setExpandedSpeechKeys(new Set())
            setSpeechErrors({})
            setCaptionTranslations({})
            setTranslationErrorKey(null)
          }
        } else if (event.type === 'error') {
          finishedCleanly = true
          const keyByCode: Record<string, string> = {
            stt_not_configured: 'languageLearning.listening.transcribeNoModel',
            ffmpeg_missing: 'languageLearning.listening.transcribeNoFfmpeg',
            no_speech: 'languageLearning.listening.transcribeNoSpeech',
            audio_download_failed: 'languageLearning.listening.transcribeDownloadError',
            audio_too_large: 'languageLearning.listening.transcribeDownloadError',
          }
          setTranscriptionErrorKey(
            (event.code && keyByCode[event.code]) || 'languageLearning.listening.transcribeError',
          )
        }
      },
      controller.signal,
    ).catch(() => {
      if (controller.signal.aborted) return
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      setTranscriptionErrorKey('languageLearning.listening.transcribeError')
    }).finally(() => {
      if (transcriptionRequest.current === controller) {
        transcriptionRequest.current = null
      }
      if (finishedCleanly || controller.signal.aborted || (typeof document !== 'undefined' && document.visibilityState !== 'hidden')) {
        setTranscribingCaptions(false)
        setTranscriptionProgress(null)
      }
    })
  }, [])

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
    if (!captionSessionId || !canTranscribeMedia) return
    const request = new AbortController()
    syncTranscriptionState(captionSessionId, request.signal)

    const onVisibilityOrFocus = () => {
      if (document.visibilityState === 'visible') {
        syncTranscriptionState(captionSessionId, request.signal)
      }
    }
    document.addEventListener('visibilitychange', onVisibilityOrFocus)
    window.addEventListener('focus', onVisibilityOrFocus)
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityOrFocus)
      window.removeEventListener('focus', onVisibilityOrFocus)
      request.abort()
    }
  }, [captionSessionId, canTranscribeMedia, syncTranscriptionState])

  const startCaptionTranscription = useCallback(() => {
    if (!captionSessionId || !canTranscribeMedia || transcribingCaptions) return
    attachTranscriptionStream(
      captionSessionId,
      (onEvent, signal) => streamListeningTranscription(captionSessionId, onEvent, signal),
      { stage: audioLink ? 'downloading' : 'extracting', completed: 0, total: 0 },
    )
  }, [attachTranscriptionStream, audioLink, canTranscribeMedia, captionSessionId, transcribingCaptions])

  const cancelCaptionTranscription = useCallback(() => {
    if (!captionSessionId) return
    transcriptionRequest.current?.abort()
    transcriptionRequest.current = null
    setTranscribingCaptions(false)
    setTranscriptionProgress(null)
    void cancelListeningTranscription(captionSessionId).catch(() => {})
  }, [captionSessionId])

  const captionSourceText = useCallback((index: number) => {
    const cue = captionRows[index]
    if (!cue) return ''
    return splitCaptionTranslation(cue.text)?.original ?? cue.text
  }, [captionRows])

  const requestSpeechAnalysis = useCallback((index: number, force = false) => {
    if (!captionSessionId) return
    const sourceText = captionSourceText(index)
    const key = normalizeSpeechSentence(sourceText)
    if (!key) return

    const activeRequest = speechRequests.current.get(key)
    if (activeRequest) {
      if (!force) return
      activeRequest.abort()
    }

    const previousSentences: string[] = []
    for (let cursor = Math.max(0, index - 2); cursor < index; cursor += 1) {
      const text = normalizeSpeechSentence(captionSourceText(cursor))
      if (text) previousSentences.push(text)
    }
    const nextSentences: string[] = []
    for (let cursor = index + 1; cursor <= Math.min(captionRows.length - 1, index + 2); cursor += 1) {
      const text = normalizeSpeechSentence(captionSourceText(cursor))
      if (text) nextSentences.push(text)
    }

    const controller = new AbortController()
    speechRequests.current.set(key, controller)
    setLoadingSpeechKeys(current => {
      const next = new Set(current)
      next.add(key)
      return next
    })
    setSpeechErrors(current => {
      if (!(key in current)) return current
      const next = { ...current }
      delete next[key]
      return next
    })

    void analyzeListeningSpeech(
      captionSessionId,
      {
        sentence: sourceText,
        previous_sentences: previousSentences,
        next_sentences: nextSentences,
        language: i18n.language || 'zh',
        force,
      },
      controller.signal,
    ).then(
      (result) => {
        if (controller.signal.aborted) return
        setSpeechAnalyses(current => ({ ...current, [result.key]: result.analysis }))
      },
      (error) => {
        if (controller.signal.aborted) return
        const status = error instanceof ApiError ? error.status : undefined
        const errorKey = status === 503
          ? 'languageLearning.listening.speechAnalysisNoModel'
          : 'languageLearning.listening.speechAnalysisError'
        setSpeechErrors(current => ({ ...current, [key]: errorKey }))
      },
    ).finally(() => {
      if (speechRequests.current.get(key) === controller) {
        speechRequests.current.delete(key)
      }
      setLoadingSpeechKeys(current => {
        if (!current.has(key)) return current
        const next = new Set(current)
        next.delete(key)
        return next
      })
    })
  }, [captionRows.length, captionSessionId, captionSourceText, i18n.language])

  const toggleSpeechAnalysis = useCallback((index: number) => {
    const key = normalizeSpeechSentence(captionSourceText(index))
    if (!key) return
    if (expandedSpeechKeys.has(key)) {
      setExpandedSpeechKeys(current => {
        const next = new Set(current)
        next.delete(key)
        return next
      })
      return
    }
    setExpandedSpeechKeys(current => {
      const next = new Set(current)
      next.add(key)
      return next
    })
    if (!speechAnalyses[key] && !loadingSpeechKeys.has(key)) {
      requestSpeechAnalysis(index, false)
    }
  }, [captionSourceText, expandedSpeechKeys, loadingSpeechKeys, requestSpeechAnalysis, speechAnalyses])

  const reanalyzeSpeech = useCallback((index: number) => {
    const key = normalizeSpeechSentence(captionSourceText(index))
    if (!key) return
    setExpandedSpeechKeys(current => {
      if (current.has(key)) return current
      const next = new Set(current)
      next.add(key)
      return next
    })
    requestSpeechAnalysis(index, true)
  }, [captionSourceText, requestSpeechAnalysis])

  const speechAnalysisProps = useMemo(() => (
    captionSessionId
      ? {
          analyses: speechAnalyses,
          expanded: expandedSpeechKeys,
          loading: loadingSpeechKeys,
          errors: speechErrors,
          onToggle: toggleSpeechAnalysis,
          onReanalyze: reanalyzeSpeech,
        }
      : undefined
  ), [captionSessionId, speechAnalyses, expandedSpeechKeys, loadingSpeechKeys, speechErrors, toggleSpeechAnalysis, reanalyzeSpeech])
  const captionVisibilityLabel = t(
    captionHiddenMode === 'none'
      ? 'languageLearning.listening.hideCaptions'
      : 'languageLearning.listening.showCaptions',
  )
  const translateButtonLabel = t(
    translatingCaptions
      ? 'languageLearning.listening.cancelTranslation'
      : translateDisabled
        ? 'languageLearning.listening.captionsTranslated'
        : 'languageLearning.listening.translateCaptions',
  )
  const loadingCaptionTrack = activeCaptionImport === null
  const pendingCaptionLabel = activeCaptionImport?.status === 'importing'
    ? t('languageLearning.listening.importing')
    : activeCaptionImport?.status === 'removing' ? t('Saving…') : ''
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
  const captionErrorKey = activeCaptionImport?.status === 'invalid-file'
    ? 'languageLearning.listening.invalidCaptionFile'
    : activeCaptionImport?.status === 'save-error'
      ? 'languageLearning.listening.captionSaveError'
      : activeCaptionImport?.status === 'load-error' ? 'languageLearning.listening.captionRestoreError' : null

  return (
    <FeaturePage className={styles.page}>
      <PageHeader
        title={title || t('languageLearning.listening')}
        meta={media && (
          <div className="flex items-center gap-1">
            <ListeningShortcutsPopover pinned={shortcutsOpen} onPinnedChange={setShortcutsOpen} />
            {originalUrl && <ListeningSourceMenu url={originalUrl} />}
          </div>
        )}
        action={
          <Link href={LANGUAGE_HOME} className={pageActionClass('secondary')}>
            <ArrowLeft size={14} aria-hidden />
            {t('navigation.languageLearning')}
          </Link>
        }
      />
      {openingSession && <p role="status">{t('languageLearning.listening.openingSession')}</p>}
      {loadError && !session && <p role="alert" className="mb-3 text-sm text-destructive">{t('languageLearning.listening.sessionError')}</p>}
      {showImport && (
        <ListeningImportCard
          url={url}
          onUrlChange={setUrl}
          importing={importing}
          importError={importError}
          onImportLink={importLink}
          onSelectFile={selectFile}
          onDropFile={dropFile}
          className={styles.firstImport}
        />
      )}
      {media && (
        <div className={styles.layout} data-media={audio ? 'audio' : 'video'}>
          <section
            className="flex min-w-0 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-sm"
            aria-label={t(audio ? 'languageLearning.listening.audioPlayer' : 'languageLearning.listening.player')}
          >
            {remoteVideo && playbackError && (
              <p role="alert" className="shrink-0 border-b border-border px-4 py-2 text-sm text-muted-foreground">
                {t('languageLearning.listening.embedError')}
              </p>
            )}
            <ListeningPlayer
              key={session?.id}
              media={media}
              url={audioUrl}
              playback={playback}
              playbackError={playbackError}
              onError={reportPlaybackError}
              onPlayback={reportPlayback}
              onSeek={seek}
              onNativeSeek={onNativeSeek}
              captionNavigation={captionNavigation}
              gapSkipping={{ enabled: skipGaps, available: canSkipGaps, onToggle: toggleSkipGaps }}
              audioPrompter={audio ? {
                cues: captionRows,
                textHidden: captionHiddenMode,
                translations: captionTranslations,
                loopIndex,
                rangeActive: rangeLoop !== null,
              } : undefined}
            />
          </section>

          <section
            className="flex min-h-0 min-w-0 flex-col rounded-2xl border border-border bg-card shadow-sm"
            aria-label={t('languageLearning.listening.captions')}
          >
            <input ref={captionInput} type="file" accept=".vtt,.srt" hidden onChange={selectCaptionFile} />
            <div className={hasCaptions
              ? 'relative flex shrink-0 flex-wrap items-center justify-between gap-x-2 gap-y-1 border-b border-border px-4 py-2'
              : 'flex min-h-56 flex-1 flex-col items-center justify-center gap-4 px-6 py-10 text-center'}
            >
              {hasCaptions && (
                <div className="flex items-center gap-1">
                  <CaptionVisibilityMenu
                    mode={captionHiddenMode}
                    label={captionVisibilityLabel}
                    onChange={setCaptionHiddenMode}
                    onQuickToggle={toggleCaptionsVisibility}
                  />
                  {showTranslateButton && (
                    <Tooltip label={translateButtonLabel}>
                      <Button
                        variant="ghost"
                        size="sm"
                        className={`${translatingCaptions ? 'gap-1.5 px-2' : 'w-9 px-0'} tabular-nums`}
                        aria-label={translateButtonLabel}
                        disabled={translateDisabled}
                        onClick={handleTranslateButtonClick}
                      >
                        {translatingCaptions ? (
                          <>
                            <Loader2 size={15} aria-hidden className="animate-spin text-primary" />
                            {translationProgress && (
                              <span className="font-mono text-xs text-muted-foreground">
                                {translationProgress.completed}/{translationProgress.total}
                              </span>
                            )}
                          </>
                        ) : (
                          <Languages size={17} aria-hidden />
                        )}
                      </Button>
                    </Tooltip>
                  )}
                  {media.provider !== 'bilibili' && (
                    <>
                      <Tooltip label={loopLabel}>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="w-9 px-0 aria-pressed:bg-primary/10 aria-pressed:text-primary"
                          aria-label={loopLabel}
                          aria-pressed={loopActive}
                          disabled={!loopActive && !canLoop}
                          onClick={toggleLoop}
                        >
                          <Repeat1 size={17} aria-hidden />
                        </Button>
                      </Tooltip>
                      <Tooltip label={rangeLabel}>
                        <Button
                          ref={rangeTrigger}
                          variant="ghost"
                          size="sm"
                          className="px-2 tabular-nums aria-expanded:bg-muted data-[active=true]:bg-primary/10 data-[active=true]:text-primary"
                          aria-label={rangeLabel}
                          aria-expanded={rangeEditor !== null}
                          aria-controls={showRangeBar ? rangeEditorId : undefined}
                          data-active={rangeLoop !== null}
                          disabled={!playback}
                          onClick={() => {
                            if (rangeEditor) {
                              setRangeDraft(null)
                              return
                            }
                            setOffsetEditorOpen(false)
                            setRangeDraft({
                              cues: captionRows,
                              firstIndex: rangeLoop?.firstIndex ?? null,
                              lastIndex: rangeLoop?.lastIndex ?? null,
                              picking: 'start',
                            })
                          }}
                        >
                          {`${PLAYBACK_RANGE_MARKERS.start}–${PLAYBACK_RANGE_MARKERS.end}`}
                        </Button>
                      </Tooltip>
                      <Tooltip label={offsetLabel}>
                        <Button
                          ref={offsetTrigger}
                          variant="ghost"
                          size="sm"
                          className={`${captionOffset !== 0 ? 'gap-1 px-2' : 'w-9 px-0'} tabular-nums aria-expanded:bg-muted data-[active=true]:bg-primary/10 data-[active=true]:text-primary`}
                          aria-label={offsetLabel}
                          aria-haspopup="dialog"
                          aria-expanded={offsetEditorOpen}
                          aria-controls={offsetEditorOpen ? offsetEditorId : undefined}
                          data-active={captionOffset !== 0}
                          onClick={() => {
                            if (!offsetEditorOpen) setRangeDraft(null)
                            setOffsetEditorOpen(open => !open)
                          }}
                        >
                          <Clock size={16} aria-hidden />
                          {captionOffset !== 0 && (
                            <span className="font-mono text-xs">{formatCaptionOffset(captionOffset)}</span>
                          )}
                        </Button>
                      </Tooltip>
                    </>
                  )}
                </div>
              )}
              {!hasCaptions && (
                <p role="status" className="text-lg font-medium text-foreground">
                  {t(loadingCaptionTrack || (remoteVideo && !currentCaptions)
                    ? 'languageLearning.listening.loadingCaptions'
                    : currentCaptions && !currentCaptions.captions
                      ? 'languageLearning.listening.captionError'
                      : audio
                        ? 'languageLearning.listening.noAudioCaptions'
                        : 'languageLearning.listening.noCaptions')}
                </p>
              )}
              {importedTrack ? (
                <ImportedCaptionBar
                  name={importedTrack.name}
                  pendingLabel={pendingCaptionLabel}
                  transcribingLabel={transcribingLabel}
                  onCancelTranscribe={transcribingCaptions ? cancelCaptionTranscription : undefined}
                  onRegenerate={canTranscribeMedia ? startCaptionTranscription : undefined}
                  onReplace={() => captionInput.current?.click()}
                  onRemove={() => void changeCaptionFile()}
                />
              ) : (
                <div className={hasCaptions ? 'ml-auto flex justify-end' : 'flex flex-col items-center gap-3'}>
                  {!hasCaptions && canTranscribeMedia && transcribingCaptions ? (
                    <div className="flex flex-col items-center gap-2" role="status">
                      <div className="flex items-center gap-2 text-sm font-medium text-foreground tabular-nums">
                        <Loader2 size={16} aria-hidden className="animate-spin text-primary" />
                        <span>{transcribingLabel}</span>
                      </div>
                      <Button variant="secondary" size="sm" onClick={cancelCaptionTranscription}>
                        {t('Cancel')}
                      </Button>
                    </div>
                  ) : (
                    <div className={hasCaptions ? 'flex items-center gap-2' : 'flex flex-wrap items-center justify-center gap-2'}>
                      {!hasCaptions && canTranscribeMedia && (
                        <Button
                          variant="primary"
                          size="lg"
                          className="gap-2 px-6"
                          disabled={loadingCaptionTrack || Boolean(pendingCaptionLabel)}
                          onClick={startCaptionTranscription}
                        >
                          <Sparkles size={16} aria-hidden />
                          {t('languageLearning.listening.generateCaptions')}
                        </Button>
                      )}
                      <Button
                        ref={button => {
                          if (button && focusCaptionImport.current) {
                            focusCaptionImport.current = false
                            button.focus()
                          }
                        }}
                        aria-describedby={hasCaptions ? undefined : 'listening-caption-formats'}
                        variant={hasCaptions || canTranscribeMedia ? 'secondary' : 'primary'}
                        size={hasCaptions ? 'sm' : 'lg'}
                        className={hasCaptions ? undefined : 'px-7'}
                        disabled={loadingCaptionTrack || Boolean(pendingCaptionLabel)}
                        onClick={() => captionInput.current?.click()}
                      >
                        {pendingCaptionLabel || t('languageLearning.listening.importCaptions')}
                      </Button>
                    </div>
                  )}
                  {!hasCaptions && (
                    <p id="listening-caption-formats" className="text-sm text-muted-foreground">
                      {t('languageLearning.listening.captionFormats')}
                    </p>
                  )}
                </div>
              )}
              {(captionErrorKey || translationErrorKey || transcriptionErrorKey) && (
                <p
                  role="alert"
                  className={`text-sm text-destructive${hasCaptions ? ' mt-2 basis-full' : ''}`}
                >
                  {t(captionErrorKey || transcriptionErrorKey || translationErrorKey!)}
                  {!captionErrorKey && transcriptionErrorKey === 'languageLearning.listening.transcribeNoModel' && (
                    <>
                      {' '}
                      <Link
                        href="/settings/voice"
                        className="font-medium underline underline-offset-4 hover:opacity-80"
                      >
                        {t('languageLearning.listening.openVoiceSettings')}
                      </Link>
                    </>
                  )}
                </p>
              )}
              {offsetEditorOpen && hasCaptions && media.provider !== 'bilibili' && (
                <CaptionOffsetEditor
                  id={offsetEditorId}
                  offsetSeconds={captionOffset}
                  triggerRef={offsetTrigger}
                  onChange={updateCaptionOffset}
                  onClose={closeOffsetEditor}
                />
              )}
            </div>
            {showRangeBar && (
              <CaptionRangeEditor
                id={rangeEditorId}
                cues={captionRows}
                duration={duration}
                firstIndex={rangeEditor ? rangeEditor.firstIndex : (rangeLoop?.firstIndex ?? null)}
                lastIndex={rangeEditor ? rangeEditor.lastIndex : (rangeLoop?.lastIndex ?? null)}
                picking={rangeEditor?.picking ?? null}
                active={rangeLoop !== null}
                onChoose={endpoint => {
                  setOffsetEditorOpen(false)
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
                }}
                onStop={() => { stopRangeLoop(); setRangeDraft(null) }}
                onCancelPicking={closeRangeEditor}
              />
            )}
            {hasCaptions && (
              <ListeningCaptionList
                cues={captionRows}
                textHidden={captionHiddenMode}
                time={playback?.time}
                playing={playback?.playing}
                readProgressTime={playback?.controller.progressTime ?? playback?.controller.currentTime}
                language={importedTrack ? undefined : currentCaptions?.captions?.language || undefined}
                duration={duration}
                loopIndex={loopIndex}
                onSeek={playback ? seek : undefined}
                range={rangeEditor ?? rangeLoop}
                pickingRange={rangeEditor?.picking ?? null}
                pickingSingleEndpoint={Boolean(rangeEditor?.singleEndpoint)}
                onSelectRangeCaption={rangeEditor ? selectRangeCaption : undefined}
                speechAnalysis={speechAnalysisProps}
                translations={captionTranslations}
              />
            )}
          </section>
        </div>
      )}
    </FeaturePage>
  )
}
