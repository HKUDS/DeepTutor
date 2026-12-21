'use client'

import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { Check, ScanText, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaAttempt, SchemaWritingAnnotation } from '@/contracts/generated/api'
import { isApiError } from '@/shared/api/errors'
import { Button } from '@/shared/ui/Button'
import styles from './writing-sheet.module.css'
import type { StoredDraftReview } from './api'
import { isVisibleAnnotation, remapDraftAnnotations } from './draft-annotations'
import type { WritingRange } from './writing-ranges'
import { writingMarkBackground, writingMarkSpans, type LocatedWritingMark } from './writing-marks'

export type RequestReview = (
  id: string, data: { text: string; draft_version: number }
) => Promise<StoredDraftReview>

export function DraftEditor({ attempt, draft, draftFontSize, reviews, busy, dirty, analyzedSelection, editorRef, onChange, onSave, requestReview, onReviewed, toolbar, onSelectionChange, marks, slots, onSelectSlot }: {
  attempt: SchemaAttempt
  draft: string
  draftFontSize: number
  reviews: StoredDraftReview[]
  busy: boolean
  dirty: boolean
  analyzedSelection?: { start: number; end: number }
  editorRef: RefObject<HTMLTextAreaElement | null>
  onChange: (text: string) => void
  onSave: () => void
  requestReview: RequestReview
  onReviewed: (review: StoredDraftReview) => void
  toolbar: HTMLDivElement | null
  onSelectionChange: (selection?: WritingRange) => void
  marks: LocatedWritingMark[]
  slots: WritingRange[]
  onSelectSlot: (range: WritingRange) => void
}) {
  const { t } = useTranslation()
  const editorId = useId()
  const [review, setReview] = useState<StoredDraftReview | undefined>(() => reviews.find(item => item.text === draft) ?? reviews[0])
  const [markedDraft, setMarkedDraft] = useState(() => ({
    text: draft,
    annotations: review ? remapDraftAnnotations(review.text, draft, review.annotations) : [],
  }))
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [active, setActive] = useState<{ annotation: SchemaWritingAnnotation; x: number; y: number }>()
  const popoverRef = useRef<HTMLDivElement>(null)
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const annotationHistory = useRef(new Map<string, readonly SchemaWritingAnnotation[]>())
  const editsDuringReview = useRef<string[] | null>(null)
  const trackedAnnotations = remapDraftAnnotations(markedDraft.text, draft, markedDraft.annotations)
  const annotations = trackedAnnotations.filter(isVisibleAnnotation)
  const markedSpans = writingMarkSpans(marks)

  function updateDraft(text: string, inputType: string | undefined) {
    const history = annotationHistory.current
    const isHistoryEdit = inputType === 'historyUndo' || inputType === 'historyRedo'
    const next = (isHistoryEdit ? history.get(text) : undefined)
      ?? remapDraftAnnotations(draft, text, trackedAnnotations)
    if (review) {
      history.delete(draft)
      history.set(draft, trackedAnnotations)
      if (history.size > 48) {
        const oldest = history.keys().next().value
        if (oldest !== undefined) history.delete(oldest)
      }
    }
    editsDuringReview.current?.push(text)
    setMarkedDraft({ text, annotations: next })
    onChange(text)
  }

  function applySuggestion(annotation: SchemaWritingAnnotation) {
    const editor = editorRef.current
    if (!editor || busy || draft.slice(annotation.start, annotation.end) !== annotation.quote) return
    const replacement = annotation.replacement
    const next = draft.slice(0, annotation.start) + replacement + draft.slice(annotation.end)
    if (next.length > editor.maxLength || next === draft) return
    setActive(undefined)
    editor.focus({ preventScroll: true })
    editor.setSelectionRange(annotation.start, annotation.end)
    // Native text editing preserves the textarea's undo and redo history.
    document.execCommand?.(replacement ? 'insertText' : 'delete', false, replacement)
    if (editor.value !== next) {
      editor.setSelectionRange(annotation.start, annotation.end)
      updateDraft(next, undefined)
    }
    if (annotation.kind === 'grammar') {
      const remaining = trackedAnnotations.filter(item => item.start !== annotation.start ||
        item.end !== annotation.end || item.kind !== annotation.kind)
      setMarkedDraft({ text: next, annotations: remapDraftAnnotations(draft, next, remaining) })
    }
  }

  function ignoreSuggestion(annotation: SchemaWritingAnnotation) {
    setMarkedDraft({ text: draft, annotations: trackedAnnotations.filter(item =>
      item.start !== annotation.start || item.end !== annotation.end || item.kind !== annotation.kind,
    ) })
    setActive(undefined)
  }

  useLayoutEffect(() => {
    const editor = editorRef.current
    if (!editor) return
    editor.style.height = 'auto'
    editor.style.height = `${editor.scrollHeight}px`
  }, [draft, draftFontSize, editorRef])

  useEffect(() => {
    if (!active) return
    const closeOnOutside = (event: PointerEvent) => {
      if (!popoverRef.current?.contains(event.target as Node)
        && !(event.target instanceof Element && event.target.closest('[data-writing-mark]')))
        setActive(undefined)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setActive(undefined)
    }
    const closeOnScroll = () => setActive(undefined)
    document.addEventListener('pointerdown', closeOnOutside)
    document.addEventListener('keydown', closeOnEscape)
    window.addEventListener('scroll', closeOnScroll, true)
    return () => {
      document.removeEventListener('pointerdown', closeOnOutside)
      document.removeEventListener('keydown', closeOnEscape)
      window.removeEventListener('scroll', closeOnScroll, true)
    }
  }, [active, editorRef])

  useEffect(() => setActive(undefined), [draft, draftFontSize])

  useEffect(() => () => {
    if (closeTimer.current) clearTimeout(closeTimer.current)
  }, [])

  function cancelClose() {
    if (closeTimer.current) clearTimeout(closeTimer.current)
    closeTimer.current = null
  }

  function scheduleClose() {
    cancelClose()
    closeTimer.current = setTimeout(() => setActive(undefined), 180)
  }

  async function checkDraft() {
    if (busy || editsDuringReview.current || !draft.trim()) return
    const editTexts: string[] = []
    editsDuringReview.current = editTexts
    setPending(true)
    setError('')
    try {
      const result = await requestReview(attempt.id, {
        text: draft, draft_version: attempt.draft_version,
      })
      const history = annotationHistory.current
      history.clear()
      let text = result.text
      let marks = result.annotations
      for (const nextText of editTexts) {
        if (history.size < 48) history.set(text, marks)
        marks = remapDraftAnnotations(text, nextText, marks)
        text = nextText
      }
      setMarkedDraft({ text, annotations: marks })
      setReview(result)
      onReviewed(result)
    } catch (err) {
      setError(t(isApiError(err) && err.status === 503
        ? 'languageWriting.feedbackNeedsModel' : 'languageWriting.feedbackError'))
    } finally {
      editsDuringReview.current = null
      setPending(false)
    }
  }

  function showAnnotation(annotation: SchemaWritingAnnotation, marker: HTMLElement) {
    cancelClose()
    const rect = marker.getBoundingClientRect()
    setActive({
      annotation,
      x: Math.max(12, Math.min(rect.left, window.innerWidth - 364)),
      y: rect.bottom > window.innerHeight - 240
        ? Math.max(12, rect.top - 220) : rect.bottom + 8,
    })
  }

  return (
    <>
      {toolbar && createPortal(
        <>
        <button type="button" className={styles.reviewButton}
          aria-keyshortcuts="Control+Enter Meta+Enter"
          disabled={busy || pending || !draft.trim()} onClick={() => void checkDraft()}>
          <ScanText size={16} aria-hidden />
          {pending ? t('languageWriting.checkingDraft')
            : review ? t('languageWriting.recheckDraft') : t('languageWriting.checkCurrentDraft')}
        </button>
        {error && <span role="alert" className="text-xs text-destructive">{error}</span>}
        </>, toolbar,
      )}
      <div>
        <label htmlFor={editorId} className="sr-only">{t('languageWriting.draft')}</label>
        <div className={styles.editorWrap}>
          {markedSpans.length > 0 && (
            <div className={styles.selectionLayer} dir="auto" aria-hidden="true">
              {markedSpans.map(({ start, end, marks }, index) => (
                <Fragment key={start}>
                  {draft.slice(markedSpans[index - 1]?.end ?? 0, start)}
                  <mark className={styles.writingMark} style={{ backgroundImage: writingMarkBackground(marks) }}>
                    {draft.slice(start, end)}
                  </mark>
                </Fragment>
              ))}
              {draft.slice(markedSpans.at(-1)?.end ?? 0)}
            </div>
          )}
          {analyzedSelection && (
            <div className={styles.selectionLayer} dir="auto" aria-hidden="true">
              {draft.slice(0, analyzedSelection.start)}
              <mark data-writing-selection className={styles.analyzedSelection}>{draft.slice(analyzedSelection.start, analyzedSelection.end)}</mark>
              {draft.slice(analyzedSelection.end)}
            </div>
          )}
          {slots.length > 0 && (
            <div className={`${styles.annotationLayer} ${styles.slotLayer}`} dir="auto" aria-hidden="true">
              {slots.map((slot, index) => (
                <Fragment key={slot.start}>
                  {draft.slice(slots[index - 1]?.end ?? 0, slot.start)}
                  <span data-writing-slot className={styles.templateSlot}
                    onMouseDown={event => event.preventDefault()} onClick={() => {
                      if (!busy) { setActive(undefined); onSelectSlot(slot) }
                    }}>
                    {draft.slice(slot.start, slot.end)}
                  </span>
                </Fragment>
              ))}
              {draft.slice(slots.at(-1)?.end ?? 0)}
            </div>
          )}
          {annotations.length > 0 && (
            <div className={styles.annotationLayer} dir="auto" aria-hidden="true">
              {annotations.map((annotation, index) => (
                <Fragment key={`${annotation.start}-${annotation.end}`}>
                  {draft.slice(annotations[index - 1]?.end ?? 0, annotation.start)}
                  <span data-writing-mark className={annotation.kind === 'spelling' ? `${styles.spellingMark} ${styles.spellingCircle}` : styles.grammarMark}
                    onMouseEnter={event => showAnnotation(annotation, event.currentTarget)}
                    onMouseLeave={scheduleClose}
                    onMouseDown={event => {
                      event.preventDefault()
                      editorRef.current?.focus()
                      editorRef.current?.setSelectionRange(annotation.start, annotation.end)
                    }}>
                    {draft.slice(annotation.start, annotation.end)}
                  </span>
                </Fragment>
              ))}
              {draft.slice(annotations.at(-1)?.end ?? 0)}
            </div>
          )}
          <textarea
            id={editorId}
            ref={editorRef}
            dir="auto"
            className={styles.editor}
            rows={18}
            maxLength={20000}
            value={draft}
            readOnly={busy}
            spellCheck={false}
            onSelect={event => {
              const editor = event.currentTarget
              const { selectionStart: start, selectionEnd: end } = editor
              const placeholder = slots.some(slot => slot.start === start && slot.end === end)
              onSelectionChange(!placeholder && editor.value.slice(start, end).trim() ? { start, end } : undefined)
            }}
            onChange={event => updateDraft(event.target.value, (event.nativeEvent as InputEvent).inputType)}
            onKeyDown={event => {
              if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.nativeEvent.isComposing) return
              if (event.key.toLowerCase() === 's') {
                event.preventDefault()
                if (!busy && dirty && !event.repeat) onSave()
              } else if (event.key === 'Enter') {
                event.preventDefault()
                if (!event.repeat) void checkDraft()
              }
            }}
            onPointerDown={() => setActive(undefined)}
          />
        </div>
      </div>
      {active && !busy && toolbar && typeof document !== 'undefined' && createPortal(
        <div ref={popoverRef} role="dialog" aria-label={t('languageWriting.issueDetail')}
          className={`${styles.issuePopover} ${styles.writingPalette}`} style={{ left: active.x, top: active.y }}
          onMouseEnter={cancelClose} onMouseLeave={scheduleClose}>
          <div className="flex items-start justify-between gap-2">
            <p className="text-sm font-semibold">
              {t(active.annotation.kind === 'spelling' ? 'languageWriting.spelling' : 'languageWriting.grammar')}
            </p>
            <button type="button" className="rounded p-1 hover:bg-muted focus-visible:outline-ring"
              aria-label={t('Close')} onClick={() => setActive(undefined)}><X size={15} aria-hidden /></button>
          </div>
          <p className="mt-2 break-words text-sm" dir="auto">
            <del className="text-muted-foreground">{active.annotation.quote}</del>
            {active.annotation.replacement && <> <span aria-hidden>→</span> <ins>{active.annotation.replacement}</ins></>}
          </p>
          <p className="mt-2 break-words text-sm leading-relaxed text-muted-foreground" dir="auto">
            {active.annotation.explanation || t('languageWriting.spellingRecheck')}
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            <Button size="sm" className="w-fit flex-none px-2.5" icon={<Check size={14} aria-hidden />} disabled={busy || pending ||
              draft.length + active.annotation.replacement.length - active.annotation.quote.length > 20000}
              onClick={() => applySuggestion(active.annotation)}>
              {t('languageWriting.applySuggestion')}
            </Button>
            <Button size="sm" variant="ghost" className="w-fit flex-none px-2.5" disabled={busy || pending}
              onClick={() => ignoreSuggestion(active.annotation)}>
              {t('languageWriting.ignoreSuggestion')}
            </Button>
          </div>
        </div>, document.body,
      )}
    </>
  )
}
