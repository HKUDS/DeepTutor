'use client'

import Link from 'next/link'
import { Check, Clock, Ellipsis, Eye, EyeOff, Languages, Loader2, Repeat1, Sparkles } from 'lucide-react'
import { useEffect, useId, useRef, useState, type ChangeEvent, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import { CaptionOffsetEditor } from './CaptionOffsetEditor'
import type { CaptionHiddenMode } from './ListeningCaptionList'
import { formatCaptionOffset } from './caption-timing'
import { PLAYBACK_RANGE_MARKERS, type ListeningCaptionTrack } from './media'
import styles from './listening.module.css'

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

export interface ListeningCaptionToolbarProps {
  hasCaptions: boolean
  isBilibili: boolean
  isAudio: boolean
  canTranscribeMedia: boolean
  loadingCaptionTrack: boolean
  loadingRemoteCaptions: boolean
  remoteCaptionsFailed: boolean
  onRetryCaptions: () => void
  importedTrack?: ListeningCaptionTrack
  pendingCaptionLabel: string
  captionHiddenMode: CaptionHiddenMode
  onCaptionHiddenModeChange: (next: CaptionHiddenMode) => void
  onQuickToggleCaptions: () => void
  showTranslateButton: boolean
  translatingCaptions: boolean
  translateDisabled: boolean
  translationProgress: { completed: number; total: number } | null
  onTranslateClick: () => void
  loopActive: boolean
  canLoop: boolean
  onToggleLoop: () => void
  rangeTriggerRef: RefObject<HTMLButtonElement | null>
  rangeEditorOpen: boolean
  rangeLoopActive: boolean
  showRangeBar: boolean
  rangeEditorId: string
  hasPlayback: boolean
  onToggleRangeEditor: () => void
  captionOffset: number
  offsetEditorOpen: boolean
  onToggleOffsetEditor: () => void
  onUpdateCaptionOffset: (nextOffset: number) => void
  onCloseOffsetEditor: () => void
  transcribingCaptions: boolean
  transcribingLabel: string
  onStartTranscription: () => void
  onCancelTranscription: () => void
  focusCaptionImportRef: RefObject<boolean>
  onSelectCaptionFile: (event: ChangeEvent<HTMLInputElement>) => void
  onRemoveCaptions: () => void
  captionErrorKey: string | null
  translationErrorKey: string | null
  transcriptionErrorKey: string | null
}

export function ListeningCaptionToolbar({
  hasCaptions,
  isBilibili,
  isAudio,
  canTranscribeMedia,
  loadingCaptionTrack,
  loadingRemoteCaptions,
  remoteCaptionsFailed,
  onRetryCaptions,
  importedTrack,
  pendingCaptionLabel,
  captionHiddenMode,
  onCaptionHiddenModeChange,
  onQuickToggleCaptions,
  showTranslateButton,
  translatingCaptions,
  translateDisabled,
  translationProgress,
  onTranslateClick,
  loopActive,
  canLoop,
  onToggleLoop,
  rangeTriggerRef,
  rangeEditorOpen,
  rangeLoopActive,
  showRangeBar,
  rangeEditorId,
  hasPlayback,
  onToggleRangeEditor,
  captionOffset,
  offsetEditorOpen,
  onToggleOffsetEditor,
  onUpdateCaptionOffset,
  onCloseOffsetEditor,
  transcribingCaptions,
  transcribingLabel,
  onStartTranscription,
  onCancelTranscription,
  focusCaptionImportRef,
  onSelectCaptionFile,
  onRemoveCaptions,
  captionErrorKey,
  translationErrorKey,
  transcriptionErrorKey,
}: ListeningCaptionToolbarProps) {
  const { t } = useTranslation()
  const captionInput = useRef<HTMLInputElement>(null)
  const offsetTrigger = useRef<HTMLButtonElement>(null)
  const offsetEditorId = useId()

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
  const loopLabel = t('languageLearning.listening.loopCurrentCaption')
  const rangeLabel = t('languageLearning.listening.rangeRepeat')
  const offsetLabel = t('languageLearning.listening.captionOffset')

  return (
    <>
      <input ref={captionInput} type="file" accept=".vtt,.srt" hidden onChange={onSelectCaptionFile} />
      <div className={hasCaptions
        ? 'relative flex shrink-0 flex-wrap items-center justify-between gap-x-2 gap-y-1 border-b border-border px-4 py-2'
        : 'flex min-h-56 flex-1 flex-col items-center justify-center gap-4 px-6 py-10 text-center'}
      >
        {hasCaptions && (
          <div className="flex items-center gap-1">
            <CaptionVisibilityMenu
              mode={captionHiddenMode}
              label={captionVisibilityLabel}
              onChange={onCaptionHiddenModeChange}
              onQuickToggle={onQuickToggleCaptions}
            />
            {showTranslateButton && (
              <Tooltip label={translateButtonLabel}>
                <Button
                  variant="ghost"
                  size="sm"
                  className={`${translatingCaptions ? 'gap-1.5 px-2' : 'w-9 px-0'} tabular-nums`}
                  aria-label={translateButtonLabel}
                  disabled={translateDisabled}
                  onClick={onTranslateClick}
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
            {!isBilibili && (
              <>
                <Tooltip label={loopLabel}>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="w-9 px-0 aria-pressed:bg-primary/10 aria-pressed:text-primary"
                    aria-label={loopLabel}
                    aria-pressed={loopActive}
                    disabled={!loopActive && !canLoop}
                    onClick={onToggleLoop}
                  >
                    <Repeat1 size={17} aria-hidden />
                  </Button>
                </Tooltip>
                <Tooltip label={rangeLabel}>
                  <Button
                    ref={rangeTriggerRef}
                    variant="ghost"
                    size="sm"
                    className="px-2 tabular-nums aria-expanded:bg-muted data-[active=true]:bg-primary/10 data-[active=true]:text-primary"
                    aria-label={rangeLabel}
                    aria-expanded={rangeEditorOpen}
                    aria-controls={showRangeBar ? rangeEditorId : undefined}
                    data-active={rangeLoopActive}
                    disabled={!hasPlayback}
                    onClick={onToggleRangeEditor}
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
                    onClick={onToggleOffsetEditor}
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
            {t(loadingCaptionTrack || loadingRemoteCaptions
              ? 'languageLearning.listening.loadingCaptions'
              : remoteCaptionsFailed
                ? 'languageLearning.listening.captionError'
                : isAudio
                  ? 'languageLearning.listening.noAudioCaptions'
                  : 'languageLearning.listening.noCaptions')}
          </p>
        )}
        {importedTrack ? (
          <ImportedCaptionBar
            name={importedTrack.name}
            pendingLabel={pendingCaptionLabel}
            transcribingLabel={transcribingLabel}
            onCancelTranscribe={transcribingCaptions ? onCancelTranscription : undefined}
            onRegenerate={canTranscribeMedia ? onStartTranscription : undefined}
            onReplace={() => captionInput.current?.click()}
            onRemove={onRemoveCaptions}
          />
        ) : (
          <div className={hasCaptions ? 'ml-auto flex justify-end' : 'flex flex-col items-center gap-3'}>
            {!hasCaptions && canTranscribeMedia && transcribingCaptions ? (
              <div className="flex flex-col items-center gap-2" role="status">
                <div className="flex items-center gap-2 text-sm font-medium text-foreground tabular-nums">
                  <Loader2 size={16} aria-hidden className="animate-spin text-primary" />
                  <span>{transcribingLabel}</span>
                </div>
                <Button variant="secondary" size="sm" onClick={onCancelTranscription}>
                  {t('Cancel')}
                </Button>
              </div>
            ) : (
              <div className={hasCaptions ? 'flex items-center gap-2' : 'flex flex-wrap items-center justify-center gap-2'}>
                {!loadingCaptionTrack && !loadingRemoteCaptions && (remoteCaptionsFailed || captionErrorKey === 'languageLearning.listening.captionRestoreError') && (
                  <Button variant="secondary" size={hasCaptions ? 'sm' : 'lg'} onClick={onRetryCaptions}>
                    {t('Retry')}
                  </Button>
                )}
                {!hasCaptions && canTranscribeMedia && (
                  <Button
                    variant="primary"
                    size="lg"
                    className="gap-2 px-6"
                    disabled={loadingCaptionTrack || Boolean(pendingCaptionLabel)}
                    onClick={onStartTranscription}
                  >
                    <Sparkles size={16} aria-hidden />
                    {t('languageLearning.listening.generateCaptions')}
                  </Button>
                )}
                <Button
                  ref={button => {
                    if (button && focusCaptionImportRef.current) {
                      focusCaptionImportRef.current = false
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
        {offsetEditorOpen && hasCaptions && !isBilibili && (
          <CaptionOffsetEditor
            id={offsetEditorId}
            offsetSeconds={captionOffset}
            triggerRef={offsetTrigger}
            onChange={onUpdateCaptionOffset}
            onClose={onCloseOffsetEditor}
          />
        )}
      </div>
    </>
  )
}
