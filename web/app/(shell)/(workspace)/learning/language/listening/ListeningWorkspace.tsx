'use client'

import Link from 'next/link'
import { ArrowLeft } from 'lucide-react'
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FeaturePage, PageHeader, pageActionClass } from '@/components/layout/FeaturePage'
import { LANGUAGE_HOME } from '@/lib/learning-routes'
import { DictationList } from './DictationList'
import { useDictation } from './useDictation'
import { CaptionRangeEditor } from './CaptionRangeEditor'
import { ListeningCaptionList, type CaptionHiddenMode } from './ListeningCaptionList'
import { ListeningCaptionToolbar } from './ListeningCaptionToolbar'
import { ListeningImportCard } from './ListeningImportCard'
import { ListeningPlayer } from './ListeningPlayer'
import { ListeningShortcutsPopover } from './ListeningShortcutsPopover'
import { ListeningSourceMenu } from './ListeningSourceMenu'
import type { ListeningCaptionTrack } from './media'
import styles from './listening.module.css'
import { useCaptionNavigation } from './useCaptionNavigation'
import { useCaptionRangeEditor } from './useCaptionRangeEditor'
import { useCaptionTranscription } from './useCaptionTranscription'
import { useCaptionTranslation } from './useCaptionTranslation'
import { useListeningCaptions } from './useListeningCaptions'
import { useListeningLoop } from './useListeningLoop'
import { useListeningSession } from './useListeningSession'
import { useListeningShortcuts } from './useListeningShortcuts'
import { useSpeechAnalysis } from './useSpeechAnalysis'

export function ListeningWorkspace({ sessionId }: { sessionId?: string }) {
  const { t } = useTranslation()
  const [captionHiddenMode, setCaptionHiddenMode] = useState<CaptionHiddenMode>('none')
  const [offsetEditorOpen, setOffsetEditorOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)

  const {
    session,
    loadError,
    openingSession,
    showImport,
    title,
    media,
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
  } = useListeningSession(sessionId)

  const captionSessionId = session?.id
  const resetDerivedRef = useRef<() => void>(() => {})

  const closeOffsetEditor = useCallback(() => {
    setOffsetEditorOpen(false)
  }, [])

  const handleCaptionsChanged = useCallback(() => {
    resetDerivedRef.current()
  }, [])

  const {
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
    focusCaptionImportRef,
    updateCaptionOffset,
    selectCaptionFile,
    changeCaptionFile,
    applyGeneratedTrack,
    captionSourceText,
  } = useListeningCaptions({
    sessionId: captionSessionId,
    remoteVideo,
    onCaptionsChanged: handleCaptionsChanged,
    onCaptionsRemoved: closeOffsetEditor,
  })

  const dictation = useDictation(session, captionRows, captionSourceText, playback)
  const writing = dictation.active

  const {
    loopIndex,
    rangeLoop,
    canLoop,
    toggleLoop,
    startRangeLoop,
    stopRangeLoop,
    seek,
    onNativeSeek,
    skipGaps,
    canSkipGaps,
    toggleSkipGaps,
  } = useListeningLoop(captionRows, playback, writing)

  const {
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
  } = useCaptionRangeEditor({
    captionRows,
    playback,
    rangeLoop,
    startRangeLoop,
    stopRangeLoop,
    onBeforeOpen: closeOffsetEditor,
  })

  const captionNavigationSource = useMemo(
    () => (hasCaptions ? { cues: captionRows, loopIndex, onSeek: (time: number) => seek(time, { exitCaptionLoop: true }) } : undefined),
    [captionRows, hasCaptions, loopIndex, seek],
  )
  const captionNavigation = useCaptionNavigation(captionNavigationSource, playback)

  const toggleCaptionsVisibility = useCallback(() => {
    setCaptionHiddenMode(mode => mode === 'none' ? 'all' : 'none')
  }, [])

  const toggleShortcutsPopover = useCallback(() => {
    setShortcutsOpen(open => !open)
  }, [])

  const closeShortcutsPopover = useCallback(() => {
    setShortcutsOpen(false)
  }, [])

  const toggleOffsetEditor = useCallback(() => {
    if (!offsetEditorOpen) clearRangeDraft()
    setOffsetEditorOpen(open => !open)
  }, [clearRangeDraft, offsetEditorOpen])

  useListeningShortcuts({
    enabled: Boolean(media) && !writing,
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

  const { speechAnalysisProps, resetSpeechAnalysis } = useSpeechAnalysis({
    sessionId: captionSessionId,
    hasCaptions,
    captionCount: captionRows.length,
    captionSourceText,
  })

  const {
    captionTranslations,
    translatingCaptions,
    translationProgress,
    translationErrorKey,
    translateDisabled,
    showTranslateButton,
    handleTranslateButtonClick,
    resetTranslations,
  } = useCaptionTranslation({
    sessionId: captionSessionId,
    hasCaptions,
    captionRows,
  })

  useLayoutEffect(() => {
    resetDerivedRef.current = () => {
      resetSpeechAnalysis()
      resetTranslations()
    }
  }, [resetSpeechAnalysis, resetTranslations])

  const handleTrackGenerated = useCallback((targetSessionId: string, track: ListeningCaptionTrack) => {
    applyGeneratedTrack(targetSessionId, track)
    resetSpeechAnalysis()
    resetTranslations()
  }, [applyGeneratedTrack, resetSpeechAnalysis, resetTranslations])

  const {
    transcribingCaptions,
    transcribingLabel,
    transcriptionErrorKey,
    startCaptionTranscription,
    cancelCaptionTranscription,
  } = useCaptionTranscription({
    sessionId: captionSessionId,
    canTranscribeMedia,
    isAudioLink: Boolean(audioLink),
    onTrackGenerated: handleTrackGenerated,
  })

  const duration = playback?.duration ?? 0
  const isBilibili = media?.provider === 'bilibili'

  return (
    <FeaturePage className={styles.page}>
      <PageHeader
        title={title || t('languageLearning.listening')}
        meta={media && (
          <div className="flex flex-wrap items-center gap-2">
            {hasCaptions && !isBilibili && (
              <div
                role="group"
                aria-label={t('languageLearning.listening.dictation')}
                className="inline-flex items-center rounded-xl border border-border/70 bg-muted/70 p-0.5 text-xs"
              >
                <button
                  type="button"
                  aria-pressed={!writing}
                  onClick={() => writing && dictation.exit()}
                  className="rounded-[10px] px-3 py-1.5 font-medium text-muted-foreground transition-all hover:text-foreground aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-sm"
                >
                  {t('languageLearning.listening.listenRead')}
                </button>
                <button
                  type="button"
                  aria-pressed={writing}
                  disabled={!playback || transcribingCaptions || loadingCaptionTrack}
                  className="rounded-[10px] px-3 py-1.5 font-medium text-muted-foreground transition-all hover:text-foreground aria-pressed:bg-card aria-pressed:text-primary aria-pressed:shadow-sm disabled:opacity-45"
                  onClick={() => {
                    if (writing) return
                    clearRangeDraft()
                    stopRangeLoop()
                    if (loopIndex !== undefined) toggleLoop()
                    closeOffsetEditor()
                    closeShortcutsPopover()
                    dictation.enter()
                  }}
                >
                  {t('languageLearning.listening.dictation')}
                </button>
              </div>
            )}
            {dictation.failed && (
              <button type="button" className="text-xs font-medium text-destructive hover:underline" onClick={dictation.retry}>
                {t('languageLearning.listening.saveRetry')}
              </button>
            )}
            <div className="flex items-center gap-1">
              <ListeningShortcutsPopover
                mode={writing ? 'dictation' : 'listening'}
                pinned={shortcutsOpen}
                onPinnedChange={setShortcutsOpen}
              />
              {originalUrl && <ListeningSourceMenu url={originalUrl} />}
            </div>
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
      {loadError && !session && (
        <p role="alert" className="mb-3 text-sm text-destructive">
          {t('languageLearning.listening.sessionError')}
        </p>
      )}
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
              onSeek={writing ? dictation.seek : seek}
              onNativeSeek={onNativeSeek}
              captionNavigation={writing ? {
                canPrevious: dictation.current > 0,
                canNext: dictation.current < captionRows.length - 1,
                onJump: direction => dictation.select(dictation.current + (direction === 'next' ? 1 : -1)),
              } : captionNavigation}
              gapSkipping={{ enabled: !writing && skipGaps, available: !writing && canSkipGaps, onToggle: toggleSkipGaps }}
              audioPrompter={audio && !writing ? {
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
            {writing && dictation.progress ? (
              <DictationList
                cues={captionRows}
                answers={dictation.answers}
                progress={dictation.progress}
                playing={dictation.playing}
                autoLoop={dictation.autoLoop}
                onToggleAutoLoop={dictation.toggleAutoLoop}
                onTogglePlay={dictation.togglePlay}
                onStepRate={dictation.stepRate}
                select={dictation.select}
                update={dictation.update}
              />
            ) : <>
              <ListeningCaptionToolbar
                hasCaptions={hasCaptions}
                isBilibili={isBilibili}
                isAudio={Boolean(audio)}
                canTranscribeMedia={canTranscribeMedia}
                loadingCaptionTrack={loadingCaptionTrack}
                loadingRemoteCaptions={loadingRemoteCaptions}
                onRetryCaptions={retryCaptions}
                remoteCaptionsFailed={Boolean(currentCaptions && !currentCaptions.captions)}
                importedTrack={importedTrack}
                pendingCaptionLabel={pendingCaptionLabel}
                captionHiddenMode={captionHiddenMode}
                onCaptionHiddenModeChange={setCaptionHiddenMode}
                onQuickToggleCaptions={toggleCaptionsVisibility}
                showTranslateButton={showTranslateButton}
                translatingCaptions={translatingCaptions}
                translateDisabled={translateDisabled}
                translationProgress={translationProgress}
                onTranslateClick={handleTranslateButtonClick}
                loopActive={loopIndex !== undefined}
                canLoop={canLoop}
                onToggleLoop={toggleLoop}
                rangeTriggerRef={rangeTriggerRef}
                rangeEditorOpen={rangeEditor !== null}
                rangeLoopActive={rangeLoop !== null}
                showRangeBar={showRangeBar}
                rangeEditorId={rangeEditorId}
                hasPlayback={Boolean(playback)}
                onToggleRangeEditor={toggleRangeEditor}
                captionOffset={captionOffset}
                offsetEditorOpen={offsetEditorOpen}
                onToggleOffsetEditor={toggleOffsetEditor}
                onUpdateCaptionOffset={updateCaptionOffset}
                onCloseOffsetEditor={closeOffsetEditor}
                transcribingCaptions={transcribingCaptions}
                transcribingLabel={transcribingLabel}
                onStartTranscription={startCaptionTranscription}
                onCancelTranscription={cancelCaptionTranscription}
                focusCaptionImportRef={focusCaptionImportRef}
                onSelectCaptionFile={selectCaptionFile}
                onRemoveCaptions={() => void changeCaptionFile()}
                captionErrorKey={captionErrorKey}
                translationErrorKey={translationErrorKey}
                transcriptionErrorKey={transcriptionErrorKey}
              />
              {showRangeBar && (
                <CaptionRangeEditor
                  id={rangeEditorId}
                  cues={captionRows}
                  duration={duration}
                  firstIndex={rangeEditor ? rangeEditor.firstIndex : (rangeLoop?.firstIndex ?? null)}
                  lastIndex={rangeEditor ? rangeEditor.lastIndex : (rangeLoop?.lastIndex ?? null)}
                  picking={rangeEditor?.picking ?? null}
                  active={rangeLoop !== null}
                  onChoose={chooseRangeEndpoint}
                  onStop={stopRange}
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
            </>}
          </section>
        </div>
      )}
    </FeaturePage>
  )
}
