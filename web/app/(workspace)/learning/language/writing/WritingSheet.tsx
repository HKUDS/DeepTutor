import { useId, useMemo, useState, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { Check, History, Locate, PenLine, Pencil, Sparkles, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaAttempt } from '@/contracts/generated/api'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { isApiError } from '@/shared/api/errors'
import { Button } from '@/shared/ui/Button'
import { IconButton } from '@/shared/ui/IconButton'
import type { RequestFeedback } from './SubmissionFeedback'
import styles from './writing-sheet.module.css'
import { DraftEditor, type RequestIgnoreAnnotation, type RequestReview } from './DraftEditor'
import { countDraftWords, writingTitle, type RequestGuidance, type RevisionChange, type StoredDraftReview, type WritingGuidance, type WritingSubmission, type WritingTask } from './api'
import { locateEvaluationQuote, type WritingRange } from './writing-ranges'
import type { LocatedWritingMark } from './writing-marks'
import { WritingHistory } from './WritingHistory'
import type { WritingSaveState } from './writing-draft-cache'
import { EvaluationStrengths } from './EvaluationStrengths'
import { latestVersionEvaluation } from './writing-evaluations'

export function WritingSheet({
  task, attempt, draft, draftFontSize, submissions, reviews, busy, dirty, analyzedSelection, editorRef, onChange, onSave, onSubmit, onReload, requestFeedback, requestReview, requestIgnoreAnnotation, onReviewed, supportPanel, requestGuidance, evaluationHistory, saveState, onRestoreDraft, toolbar, onLocateQuote, onAddressSuggestion, onRename, requestComparison, onSelectionChange, marks, slots, onSelectSlot, historyToolbar, historyOpen, onHistoryChange,
}: {
  task: WritingTask
  attempt: SchemaAttempt
  draft: string
  draftFontSize: number
  submissions: WritingSubmission[]
  reviews: StoredDraftReview[]
  busy: boolean
  dirty: boolean
  analyzedSelection?: { start: number; end: number }
  editorRef: RefObject<HTMLTextAreaElement | null>
  onChange: (text: string) => void
  onSave: () => void
  onSubmit: (note: string) => Promise<boolean>
  onReload: () => void
  requestFeedback: RequestFeedback
  requestReview: RequestReview
  requestIgnoreAnnotation: RequestIgnoreAnnotation
  onReviewed: (review: StoredDraftReview) => void
  supportPanel: ReactNode
  requestGuidance: RequestGuidance
  evaluationHistory: WritingGuidance[]
  saveState: WritingSaveState
  onRestoreDraft?: () => void
  toolbar: HTMLDivElement | null
  historyToolbar: HTMLDivElement | null
  historyOpen: boolean
  onHistoryChange: (open: boolean) => void
  onLocateQuote: (range: WritingRange) => void
  onAddressSuggestion: (id: string, index: number, addressed: boolean) => Promise<void>
  onRename: (title: string) => Promise<boolean>
  requestComparison: (id: string) => Promise<RevisionChange[]>
  onSelectionChange: (selection?: WritingRange) => void
  marks: LocatedWritingMark[]
  slots: WritingRange[]
  onSelectSlot: (range: WritingRange) => void
}) {
  const { t } = useTranslation()
  const historyId = useId()
  const draftId = useId()
  const currentEvaluation = latestVersionEvaluation(evaluationHistory, attempt.id, attempt.draft_version, draft)
  const evaluation = currentEvaluation
    ?? evaluationHistory[0]
  const [evaluating, setEvaluating] = useState(false)
  const [evaluationError, setEvaluationError] = useState('')
  const [addressing, setAddressing] = useState(false)
  const [suggestionError, setSuggestionError] = useState('')
  const [titleInput, setTitleInput] = useState<string>()
  const [versionNote, setVersionNote] = useState<string>()
  const wordCount = useMemo(() => countDraftWords(draft), [draft])
  const title = writingTitle(task, draft, t('languageWriting.freeMode'))
  const versionText = draft.trimEnd()
  const canSaveVersion = !busy && !!versionText && submissions[0]?.text.trimEnd() !== versionText
  function selectView(showHistory: boolean) {
    if (showHistory === historyOpen) return
    if (showHistory) setTitleInput(undefined)
    onHistoryChange(showHistory)
    requestAnimationFrame(() => {
      const target = showHistory
        ? document.getElementById(historyId)
        : editorRef.current
      const bounds = target?.getBoundingClientRect()
      if (bounds && (bounds.top >= window.innerHeight || bounds.bottom <= 0)) {
        target?.scrollIntoView?.({ block: 'start' })
      }
      target?.focus({ preventScroll: true })
    })
  }

  async function evaluateDraft() {
    if (busy || evaluating || !draft.trim()) return
    setEvaluating(true)
    setEvaluationError('')
    requestAnimationFrame(() => document.getElementById('writing-evaluation-title')?.scrollIntoView({ block: 'center' }))
    try {
      await requestGuidance(attempt.id, {
        mode: 'evaluation', text: draft, draft_version: attempt.draft_version, selection: '',
      })
    } catch (err) {
      setEvaluationError(t(isApiError(err) && err.status === 409 ? 'languageWriting.conflict'
        : isApiError(err) && err.status === 503 ? 'languageCoach.needsModel' : 'languageCoach.error'))
    } finally {
      setEvaluating(false)
    }
  }

  async function addressSuggestion(index: number, addressed: boolean) {
    if (!evaluation || addressing) return
    setAddressing(true)
    setSuggestionError('')
    try {
      await onAddressSuggestion(evaluation.id, index, addressed)
    } catch {
      setSuggestionError(t('languageWriting.suggestionSaveError'))
    } finally {
      setAddressing(false)
    }
  }

  return (
    <>
      <section data-writing-sheet aria-labelledby="writing-sheet-title"
        className={`${styles.sheet} min-w-0`}>
        <header className={styles.header}>
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <PenLine size={15} aria-hidden />
            <span dir="auto">{task.target_language}</span>
            {task.level && <span>{task.level}</span>}
          </div>
          <div className="mt-1.5 flex min-w-0 items-center gap-1">
            <h2 id="writing-sheet-title" dir="auto"
              className={!historyOpen && titleInput !== undefined ? 'sr-only' : 'min-w-0 break-words font-serif text-2xl leading-tight sm:text-3xl'}>
              {title}
            </h2>
            {!historyOpen && (titleInput === undefined ? (
              <IconButton size="sm" label={t('languageWriting.renameDraft')} disabled={busy}
                icon={<Pencil size={14} aria-hidden />} onClick={() => setTitleInput(title)} />
            ) : (
              <form className="flex min-w-0 flex-1 items-center gap-1" onSubmit={async event => {
                event.preventDefault()
                if (!busy && titleInput.trim() && await onRename(titleInput.trim())) setTitleInput(undefined)
              }}>
                <input autoFocus dir="auto" aria-label={t('languageWriting.draftTitle')} maxLength={200}
                  value={titleInput} onChange={event => setTitleInput(event.target.value)}
                  onKeyDown={event => {
                    if (event.key === 'Escape' && !busy) {
                      event.preventDefault()
                      setTitleInput(undefined)
                    }
                  }}
                  className={`${styles.textEntry} min-w-0 w-full bg-transparent font-serif text-2xl leading-tight underline decoration-primary/40 underline-offset-4 sm:text-3xl`} />
                <IconButton size="sm" type="submit" label={t('Save')} disabled={busy || !titleInput.trim()}
                  className="text-primary" icon={<Check size={16} aria-hidden />} />
                <IconButton size="sm" label={t('Cancel')} disabled={busy}
                  icon={<X size={16} aria-hidden />} onClick={() => setTitleInput(undefined)} />
              </form>
            ))}
          </div>
          <p dir="auto" className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-relaxed text-muted-foreground">
            {task.instructions}
          </p>
        </header>
        <div hidden={!historyOpen}>
          <WritingHistory id={historyId} submissions={submissions}
            requestComparison={requestComparison} requestFeedback={requestFeedback}
            evaluationHistory={evaluationHistory} visible={historyOpen} />
        </div>
        <div id={draftId} hidden={historyOpen}>
          {onRestoreDraft && (
            <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3 text-sm sm:px-8">
              <p>{t('languageWriting.recoveryAvailable')}</p>
              <button type="button" className={pageActionClass('secondary')} disabled={busy} onClick={onRestoreDraft}>
                {t('languageWriting.restoreLocalDraft')}
              </button>
            </div>
          )}
          <DraftEditor key={attempt.id} attempt={attempt} draft={draft} draftFontSize={draftFontSize} reviews={reviews} busy={busy || historyOpen} dirty={dirty}
            analyzedSelection={analyzedSelection} editorRef={editorRef} onChange={onChange}
            onSave={onSave} requestReview={requestReview} requestIgnoreAnnotation={requestIgnoreAnnotation} onReviewed={onReviewed} toolbar={toolbar}
            onSelectionChange={onSelectionChange} marks={marks} slots={slots} onSelectSlot={onSelectSlot} />
          {toolbar && createPortal(
            <button type="button" className={pageActionClass('secondary')} disabled={busy || historyOpen || evaluating || !draft.trim()}
              onClick={() => void evaluateDraft()}>
              <Sparkles size={14} aria-hidden />
              {t(evaluating ? 'languageWriting.evaluating' : 'languageWriting.evaluateDraft')}
            </button>, toolbar,
          )}
          <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-4 py-2.5 sm:px-8">
            <div className="flex flex-wrap items-center gap-x-2 text-xs tabular-nums text-muted-foreground">
              <span role="status">{t(saveState === 'saving' ? 'languageWriting.autosaving'
                : saveState === 'conflict' ? 'languageWriting.conflict'
                : saveState === 'failed' && dirty ? 'languageWriting.autosaveFailed'
                : dirty ? 'languageWriting.unsaved' : 'languageWriting.autosaved')}</span>
              {((saveState === 'failed' && dirty) || saveState === 'conflict') && (
                <>
                  {saveState === 'failed' && <button type="button" className="underline underline-offset-2" disabled={busy} onClick={onSave}>
                    {t('languageWriting.retry')}
                  </button>}
                  <button type="button" className="underline underline-offset-2" disabled={busy} onClick={onReload}>
                    {t('languageWriting.reloadDraft')}
                  </button>
                </>
              )}
              <span aria-hidden>·</span>
              <span>{t('languageWriting.draftWordCount', { words: wordCount })}</span>
            </div>
            <Button size="sm" variant="secondary" disabled={!canSaveVersion || versionNote !== undefined}
              onClick={() => setVersionNote('')}>{t('languageWriting.submit')}</Button>
          </footer>
          {versionNote !== undefined && (
            <form className="flex flex-wrap items-end gap-2 border-t border-border px-4 py-3 sm:px-8" onSubmit={async event => {
              event.preventDefault()
              if (canSaveVersion && await onSubmit(versionNote)) setVersionNote(undefined)
            }}>
              <label className="grid min-w-0 flex-1 basis-52 gap-1 text-xs">
                {t('languageWriting.versionNote')}
                <input autoFocus maxLength={240} value={versionNote} onChange={event => setVersionNote(event.target.value)}
                  className={`${styles.textEntry} w-full rounded-lg border border-input bg-card px-3 py-2 text-sm`} />
              </label>
              <Button size="sm" type="submit" disabled={!canSaveVersion}>{t('languageWriting.submit')}</Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => setVersionNote(undefined)}>{t('Cancel')}</Button>
            </form>
          )}
          {(evaluation || evaluating || evaluationError) && (
            <section className="border-t border-border px-4 py-4 sm:px-8" aria-labelledby="writing-evaluation-title">
              <h3 id="writing-evaluation-title" className="text-sm font-semibold">{t('languageWriting.evaluationTitle')}</h3>
              <div className="mt-2 min-w-0 break-words" aria-live="polite" aria-busy={evaluating}>
                {evaluating && <p role="status" className="text-sm text-muted-foreground">{t('languageWriting.evaluating')}</p>}
                {evaluationError && <p role="alert" className="text-sm text-destructive">{evaluationError}</p>}
                {evaluation && (
                  <>
                    {!currentEvaluation && <p className="mb-2 text-xs text-muted-foreground">{t('languageCoach.stale')}</p>}
                    <EvaluationStrengths evaluation={evaluation} draft={draft} onLocate={onLocateQuote} />
                    {!!evaluation.suggestions?.length && (
                      <div className="mt-3 space-y-2">
                        <h4 className="text-sm font-semibold">{t('languageWriting.evaluationSuggestions')}</h4>
                        {suggestionError && <p role="alert" className="text-sm text-destructive">{suggestionError}</p>}
                        {evaluation.suggestions.map((suggestion, index) => {
                          const location = locateEvaluationQuote(evaluation.draft_text, draft, suggestion.quote)
                          return (
                            <div key={index} className="rounded-lg border border-border bg-card p-3">
                              <p className="text-sm leading-relaxed" dir="auto">{suggestion.advice}</p>
                              {suggestion.quote && (
                                <blockquote className="mt-2 whitespace-pre-wrap border-s-2 border-primary/40 ps-2 text-xs text-muted-foreground" dir="auto">
                                  {suggestion.quote}
                                </blockquote>
                              )}
                              {location && (
                                <Button size="sm" variant="ghost" className="mt-1" icon={<Locate size={14} aria-hidden />}
                                  onClick={() => onLocateQuote(location)}>
                                  {t('languageCoach.locatePassage')}
                                </Button>
                              )}
                              {suggestion.quote && !location && (
                                <p className="mt-2 text-xs text-muted-foreground">{t('languageWriting.evaluationQuoteUnavailable')}</p>
                              )}
                              <label className="mt-2 flex w-fit items-center gap-2 text-xs text-muted-foreground">
                                <input type="checkbox" className="accent-primary" checked={!!suggestion.addressed}
                                  disabled={addressing} onChange={event => void addressSuggestion(index, event.target.checked)} />
                                {t('languageWriting.suggestionAddressed')}
                              </label>
                            </div>
                          )
                        })}
                      </div>
                    )}
                    {evaluation.draft_text !== draft && (
                      <details className="mt-3 rounded-lg border border-border px-3 py-2 text-xs">
                        <summary className="cursor-pointer">{t('languageWriting.reviewedDraft')}</summary>
                        <p className="mt-2 whitespace-pre-wrap break-words text-sm" dir="auto">{evaluation.draft_text}</p>
                      </details>
                    )}
                  </>
                )}
              </div>
            </section>
          )}
        </div>
      </section>
      {supportPanel}
      {historyToolbar && createPortal(
        <div role="group" aria-label={t('languageWriting.view')} className="flex items-center gap-1">
          <button type="button" className={`${pageActionClass('secondary')} aria-pressed:border-primary/30 aria-pressed:bg-primary/10 aria-pressed:text-primary`}
            aria-pressed={!historyOpen} aria-controls={draftId} onClick={() => selectView(false)}>
            <PenLine size={15} aria-hidden />{t('languageWriting.draft')}
          </button>
          <button type="button" className={`${pageActionClass('secondary')} aria-pressed:border-primary/30 aria-pressed:bg-primary/10 aria-pressed:text-primary`}
            aria-pressed={historyOpen} aria-controls={historyId} onClick={() => selectView(true)}>
            <History size={15} aria-hidden />{t('languageWriting.history')}
          </button>
        </div>,
        historyToolbar,
      )}
    </>
  )
}
