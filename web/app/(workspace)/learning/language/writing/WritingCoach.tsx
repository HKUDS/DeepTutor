'use client'

import { useEffect, useRef, useState, type RefObject } from 'react'
import { Brackets, Copy, Locate, Lightbulb, ListChecks, Pencil, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { isApiError } from '@/shared/api/errors'
import type { SchemaAttempt } from '@/contracts/generated/api'
import MarkdownRenderer from '@/components/common/MarkdownRenderer'
import { Button } from '@/shared/ui/Button'
import type { PatternSource, RequestGuidance, WritingGuidance, WritingMarkColor } from './api'
import { WritingFeedbackHistory } from './WritingFeedbackHistory'
import { SelectionCoachMenu } from './SelectionCoachMenu'
import { excerptPreview, remapUnchangedRanges, templateSlots, type WritingRange } from './writing-ranges'
import styles from './writing-sheet.module.css'

type Mode = 'plan' | 'hint' | 'paragraph' | 'patterns'
type Range = { start: number; end: number }
type Passage = Range & { text: string }
type AppliedPattern = { passage: Passage; baseDraft: string; index: number }

function locateAppliedPattern(applied: AppliedPattern, draft: string) {
  const { text, start, end } = applied.passage
  const [range] = remapUnchangedRanges(text, draft, [{ start, end }])
  if (range && draft.slice(range.start, range.end) === text.slice(start, end)) return range
}

const coachActions = [
  { mode: 'plan', label: 'languageCoach.plan', shortLabel: 'languageCoach.planShort', Icon: ListChecks },
  { mode: 'hint', label: 'languageCoach.hint', shortLabel: 'languageCoach.hintShort', Icon: Lightbulb },
  { mode: 'patterns', label: 'languageCoach.patterns', shortLabel: 'languageCoach.patternsShort', Icon: Brackets },
] as const

function relocatePassage(passage: Passage, draft: string): Range | undefined {
  const { text, start, end } = passage
  if (text === draft) return { start, end }
  const delta = draft.length - text.length
  let left = 0
  while (left < text.length && left < draft.length && text[left] === draft[left]) left++
  let right = text.length
  while (right > left && right + delta > left && text[right - 1] === draft[right + delta - 1]) right--
  if (right <= start) return { start: start + delta, end: end + delta }
  if (left >= end) return { start, end }
  if (left >= start && right <= end && end + delta > start) return { start, end: end + delta }
}

function locatePatternSource(batch: WritingGuidance, draft: string): Range | undefined {
  if (!batch.selection.trim()) return
  const start = batch.selection_start ?? batch.draft_text.indexOf(batch.selection)
  if (start < 0 || (batch.selection_start == null && batch.draft_text.indexOf(batch.selection, start + 1) >= 0)) return
  const end = start + batch.selection.length
  if (batch.draft_text.slice(start, end) !== batch.selection) return
  const range = relocatePassage({ text: batch.draft_text, start, end }, draft)
  if (range && draft.slice(range.start, range.end) === batch.selection) return range
}

export function WritingCoach({ attempt, draft, editorRef, requestGuidance, onAnalyzeSelection, onDraftChange, selection: selectedRange, onOpenCoach, onRevealDraft, history, onMark, viewingHistory = false }: {
  attempt: SchemaAttempt
  draft: string
  editorRef: RefObject<HTMLTextAreaElement | null>
  requestGuidance: RequestGuidance
  onAnalyzeSelection: (start: number, end: number) => void
  onDraftChange: (text: string) => void
  selection?: WritingRange
  onOpenCoach: () => void
  onRevealDraft: () => void
  history: WritingGuidance[]
  viewingHistory?: boolean
  onMark: (range: WritingRange, color: WritingMarkColor) => void
}) {
  const { t } = useTranslation()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [selectedId, setSelectedId] = useState<string>()
  const [copied, setCopied] = useState<string>()
  const [appliedPatterns, setAppliedPatterns] = useState<Record<string, AppliedPattern>>({})
  const guidance = history.find(item => item.id === selectedId) ?? history[0]
  const responseRef = useRef<HTMLDivElement>(null)
  const stale = guidance && guidance.draft_text !== draft

  useEffect(() => {
    if (responseRef.current) responseRef.current.scrollTop = 0
  }, [guidance?.id])

  const applied = guidance && appliedPatterns[guidance.id]
  const appliedRange = applied && locateAppliedPattern(applied, draft)
  const originalRange = guidance?.mode === 'patterns' ? locatePatternSource(guidance, draft) : undefined
  const patternRange = appliedRange ?? (
    !applied || applied.baseDraft === draft || guidance?.pattern_source !== 'paragraph' ? originalRange : undefined
  )

  async function ask(mode: Mode, range?: Range, previousBatch?: WritingGuidance) {
    if (pending || viewingHistory) return
    const editor = editorRef.current
    if (mode === 'hint' && !range) range = selectedRange
    let selection = ''
    let patternSource: PatternSource | undefined
    if (mode === 'paragraph' || mode === 'patterns' || (mode === 'hint' && range)) {
      let start = range?.start ?? editor?.selectionStart ?? 0
      let end = range?.end ?? editor?.selectionEnd ?? 0
      if (mode === 'patterns') {
        patternSource = (range && previousBatch?.pattern_source) || (start !== end ? 'selection' : 'paragraph')
        if (patternSource === 'paragraph' && !range) {
          const nextLine = draft.indexOf('\n', end)
          start = start === 0 ? 0 : draft.lastIndexOf('\n', start - 1) + 1
          end = nextLine < 0 ? draft.length : nextLine
        }
      }
      selection = draft.slice(start, end)
      if (!selection.trim() || editor?.value !== draft) {
        setError(t(mode === 'patterns' ? 'languageCoach.patternNeedsText' : 'languageCoach.selectParagraph'))
        return
      }
      if (Array.from(selection).length > 3000) {
        setError(t('languageCoach.shorterSelection'))
        return
      }
      range = { start, end }
      onAnalyzeSelection(start, end)
    }
    setPending(true)
    setError('')
    setCopied(undefined)
    try {
      const result = await requestGuidance(attempt.id, {
        mode, text: draft, draft_version: attempt.draft_version, selection, selection_start: range?.start,
        pattern_source: patternSource,
        previous_patterns: previousBatch?.patterns?.map(pattern => pattern.template),
      })
      setSelectedId(result.id)
    } catch (err) {
      setError(t(isApiError(err) && err.status === 409 ? 'languageWriting.conflict'
        : isApiError(err) && err.status === 503 ? 'languageCoach.needsModel' : 'languageCoach.error'))
    } finally {
      setPending(false)
    }
  }

  function refreshPatterns(batch: WritingGuidance) {
    const range = locatePatternSource(batch, draft)
    if (!range) {
      setError(t('languageCoach.patternRefreshContext'))
      return
    }
    void ask('patterns', range, batch)
  }

  async function copyPattern(template: string, id: string) {
    setError('')
    setCopied(undefined)
    try {
      await navigator.clipboard.writeText(template)
      setCopied(id)
    } catch {
      setError(t('languageCoach.patternCopyError'))
    }
  }

  function applyPattern(template: string, index: number) {
    const editor = editorRef.current
    if (!guidance || !editor || editor.readOnly || editor.value !== draft || !patternRange) return
    const source = draft.slice(patternRange.start, patternRange.end)
    const trailing = source.match(/\s*$/u)?.[0] ?? ''
    const continuesParagraph = !appliedRange && guidance.pattern_source === 'paragraph'
    const end = continuesParagraph ? patternRange.end - trailing.length : patternRange.end
    const start = continuesParagraph ? end : patternRange.start
    const prefix = continuesParagraph
      ? (/[^\s\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}，。！？、；：]$/u.test(source.trimEnd()) ? ' ' : '')
      : (source.match(/^\s*/u)?.[0] ?? '')
    const insertion = prefix + template + (continuesParagraph ? '' : trailing)
    const next = draft.slice(0, start) + insertion + draft.slice(end)
    if (next.length > editor.maxLength) {
      setError(t('languageCoach.patternDraftLimit'))
      return
    }
    setError('')
    onRevealDraft()
    editor.focus()
    editor.setSelectionRange(start, end)
    // The native input event updates annotations and keeps the change undoable.
    document.execCommand?.('insertText', false, insertion)
    if (editor.value !== next) onDraftChange(next)
    const firstSlot = templateSlots(insertion)[0]
    const first = firstSlot
      ? { start: start + firstSlot.start, end: start + firstSlot.end }
      : { start: start + insertion.length, end: start + insertion.length }
    setAppliedPatterns(previous => ({
      ...previous,
      [guidance.id]: {
        passage: { text: next, start, end: start + insertion.length },
        baseDraft: appliedRange && applied ? applied.baseDraft : draft,
        index,
      },
    }))
    requestAnimationFrame(() => {
      if (editor.value === next && document.activeElement === editor) {
        editor.setSelectionRange(first.start, first.end)
      }
    })
  }

  function findPassage(recheck: boolean) {
    const start = guidance?.selection_start ?? guidance?.draft_text.indexOf(guidance.selection) ?? -1
    const passage = guidance?.selection && start >= 0
      ? { text: guidance.draft_text, start, end: start + guidance.selection.length }
      : undefined
    const range = passage && relocatePassage(passage, draft)
    if (!range || !draft.slice(range.start, range.end).trim()) {
      setError(t('languageCoach.reselectPassage'))
      editorRef.current?.focus()
      return
    }
    setError('')
    if (recheck) {
      void ask(guidance?.mode === 'hint' ? 'hint' : 'paragraph', range)
      return
    }
    onAnalyzeSelection(range.start, range.end)
    onRevealDraft()
    const editor = editorRef.current
    editor?.focus({ preventScroll: true })
    editor?.setSelectionRange(range.start, range.end)
    requestAnimationFrame(() => {
      editor?.parentElement?.querySelector('[data-writing-selection]')?.scrollIntoView({ block: 'center' })
    })
  }

  return (
    <div className="lg:flex lg:h-full lg:flex-col">
      <div className="grid shrink-0 grid-cols-3 gap-0.5 rounded-lg bg-muted/60 p-0.5">
        {coachActions.map(({ mode, label, shortLabel, Icon }) => (
          <Button key={mode} size="sm" variant="ghost"
            className="min-w-0 gap-1 px-1 text-foreground"
            disabled={pending || viewingHistory} icon={<Icon className="shrink-0" size={14} aria-hidden />}
            aria-label={t(label)} title={t(label)} onClick={() => void ask(mode)}>
            {t(shortLabel)}
          </Button>
        ))}
      </div>
      {selectedRange && !pending && editorRef.current && (
        <SelectionCoachMenu key={`${selectedRange.start}-${selectedRange.end}`}
          editor={editorRef.current} draft={draft} range={selectedRange}
          onMark={color => onMark(selectedRange, color)}
          onAction={mode => {
            onOpenCoach()
            void ask(mode, selectedRange)
          }} />
      )}
      {pending && <p role="status" className="mt-3 shrink-0 text-sm">{t('languageCoach.pending')}</p>}
      {error && <p role="alert" className="mt-3 shrink-0 text-sm text-destructive">{error}</p>}
      <div className={`lg:flex lg:flex-1 lg:flex-col ${guidance ? 'lg:min-h-56' : 'lg:min-h-0'}`}>
        {guidance && (
          <div ref={responseRef} className={`mt-3 border-t border-border pt-3 ${styles.coachResponse}`} aria-live="polite">
            <p className="text-xs font-medium text-muted-foreground">
              {t(`languageCoach.${guidance.mode}Label`)}
              {stale && <> · {t('languageCoach.olderDraft')}</>}
            </p>
            {(guidance.mode === 'paragraph' || (guidance.mode === 'hint' && guidance.selection)) && (
              <div className="mt-2 grid gap-2">
                <p className="break-words border-s-2 border-primary/40 ps-2 text-xs text-muted-foreground" dir="auto" title={guidance.selection}>
                  {excerptPreview(guidance.selection, 120)}
                </p>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={pageActionClass('secondary')} disabled={pending || viewingHistory} onClick={() => findPassage(false)}>
                    <Locate size={14} aria-hidden />{t('languageCoach.locatePassage')}
                  </button>
                  <button type="button" className={pageActionClass('secondary')} disabled={pending || viewingHistory} onClick={() => findPassage(true)}>
                    <RotateCcw size={14} aria-hidden />{t('languageCoach.recheckPassage')}
                  </button>
                </div>
              </div>
            )}
            {guidance.mode === 'patterns' ? (
              <div className="mt-2 grid min-w-0 gap-2">
                <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                  <p className="text-xs text-muted-foreground">
                    {t(guidance.pattern_source === 'selection' ? 'languageCoach.patternFromSelection' : 'languageCoach.patternFromParagraph')}
                  </p>
                  <Button size="sm" variant="ghost" disabled={pending || viewingHistory} icon={<RotateCcw size={14} aria-hidden />}
                    onClick={() => refreshPatterns(guidance)}>
                    {t('languageCoach.patternRefresh')}
                  </Button>
                </div>
                <p className="break-words border-s-2 border-border ps-2 text-xs text-muted-foreground" dir="auto" title={guidance.selection}>
                  {excerptPreview(guidance.selection)}
                </p>
                {!patternRange && (
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    {t('languageCoach.patternRefreshContext')}
                  </p>
                )}
                {guidance.patterns?.map((pattern, index) => {
                  const id = `${guidance.id}-${index}`
                  const isApplied = !!appliedRange && applied?.index === index
                  return (
                    <div key={id} className="grid min-w-0 gap-1 border-t border-border py-2.5">
                      <p className="text-xs font-medium text-muted-foreground" dir="auto">{pattern.label}</p>
                      <p className="break-words font-serif text-base leading-snug" dir="auto">{pattern.template}</p>
                      <p className="break-words text-xs leading-relaxed text-muted-foreground" dir="auto">{pattern.explanation}</p>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5">
                        <Button size="sm" variant="secondary" className="border-primary/20 bg-primary/10 text-primary hover:bg-primary/15"
                          disabled={viewingHistory || !patternRange || isApplied} icon={<Pencil size={14} aria-hidden />}
                          title={t(guidance.pattern_source === 'paragraph' ? 'languageCoach.patternApplyContinuation' : 'languageCoach.patternApplyReplacement')}
                          onClick={() => applyPattern(pattern.template, index)}>
                          {t(isApplied ? 'languageCoach.patternApplied' : 'languageCoach.patternApply')}
                        </Button>
                        <Button size="sm" variant="ghost" icon={<Copy size={14} aria-hidden />} onClick={() => void copyPattern(pattern.template, id)}>
                          {t(copied === id ? 'languageCoach.patternCopied' : 'languageCoach.patternCopy')}
                        </Button>
                      </div>
                    </div>
                  )
                })}
              </div>
            ) : (
              <div className="mt-2 min-w-0 break-words" dir="auto">
                <MarkdownRenderer content={guidance.message} variant="compact" />
              </div>
            )}
          </div>
        )}
        <WritingFeedbackHistory entries={history} selectedId={guidance?.id}
          label={t('languageCoach.history')} onSelect={setSelectedId} />
      </div>
    </div>
  )
}
