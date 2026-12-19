import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Circle,
  CircleAlert,
  Eye,
  Lightbulb,
  Pause,
  Play,
  Repeat1,
  Sparkles,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue, SchemaDictationAttempt, SchemaDictationProgress } from '@/contracts/generated/api'
import { Tooltip } from '@/shared/ui/Tooltip'
import { extractWords, gradeSlots, isCjkChar, wordSlots, type SlotStatus } from './dictation'
import { formatCueTime } from './media'
import { blank } from './useDictation'
import styles from './listening.module.css'

type FilterMode = 'all' | 'todo' | 'mistakes'

export interface DictationWorkspaceProps {
  cues: readonly SchemaCaptionCue[]
  answers: string[]
  progress: SchemaDictationProgress
  playing: boolean
  autoLoop: boolean
  onToggleAutoLoop: () => void
  onTogglePlay: () => void
  onStepRate: (direction: -1 | 1) => void
  select: (index: number) => void
  update: (index: number, row: SchemaDictationAttempt, immediate?: boolean) => void
}

const OVERLAY_SELECTOR = '[role="menu"], [role="dialog"], [role="alertdialog"]'

function isRowCorrect(row: SchemaDictationAttempt) {
  return row.checked != null && row.checked === row.draft && row.score === 100
}

function isRowDone(row: SchemaDictationAttempt, hasWords = true) {
  if (!hasWords) return true
  return row.revealed || isRowCorrect(row)
}

function isRowMistake(row: SchemaDictationAttempt, hasWords = true) {
  if (!hasWords) return false
  if (row.revealed) return true
  if (row.first_score != null && row.first_score < 100) return true
  if (row.score != null && row.score < 100) return true
  return false
}

function initSlotValues(row: SchemaDictationAttempt, count: number): string[] {
  if (Array.isArray(row.slots) && row.slots.length === count) {
    return row.slots.map(v => v ?? '')
  }
  const words = extractWords(row.draft)
  return Array.from({ length: count }, (_, i) => words[i] ?? '')
}

function serializeSlots(values: readonly string[]): string {
  return values.map(v => v.trim()).filter(Boolean).join(' ')
}

function isInsideOverlay(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  if (!el || typeof el.closest !== 'function') return false
  return Boolean(el.closest(OVERLAY_SELECTOR))
}

const CompactCueItem = memo(function CompactCueItem({
  index,
  timestamp,
  active,
  row,
  answer,
  onSelect,
}: {
  index: number
  timestamp: string
  active: boolean
  row: SchemaDictationAttempt
  answer: string
  onSelect: (index: number) => void
}) {
  const { t } = useTranslation()
  const wordCount = useMemo(() => wordSlots(answer).length, [answer])
  const hasWords = wordCount > 0
  const correct = !hasWords || isRowCorrect(row)
  const done = isRowDone(row, hasWords)
  const hasMistake = hasWords && !correct && (row.revealed || (row.score != null && row.score < 100))

  const preview = done
    ? answer
    : row.draft.trim()
      ? row.draft.trim()
      : t('languageLearning.listening.dictationNotStarted')

  return (
    <li data-current={active}>
      <button
        type="button"
        onClick={() => onSelect(index)}
        aria-current={active ? 'true' : undefined}
        className={`group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs transition-colors ${
          active
            ? 'bg-primary/10 text-foreground ring-1 ring-inset ring-primary/25'
            : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground'
        }`}
      >
        <span className="shrink-0" aria-hidden>
          {correct ? (
            <CheckCircle2 size={14} className="text-emerald-600 dark:text-emerald-400" />
          ) : hasMistake ? (
            <CircleAlert size={14} className="text-amber-500" />
          ) : (
            <Circle size={14} className={active ? 'text-primary' : 'text-muted-foreground/45'} />
          )}
        </span>
        <span className="w-6 shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground">
          {index + 1}
        </span>
        <span className="shrink-0 rounded bg-muted/80 px-1.5 py-0.5 font-mono text-[11px] tabular-nums text-muted-foreground">
          {timestamp}
        </span>
        <span
          className={`min-w-0 flex-1 truncate ${
            done || row.draft.trim() ? 'text-foreground/90' : 'italic text-muted-foreground/70'
          }`}
        >
          {preview}
        </span>
        {row.score != null ? (
          <span
            className={`shrink-0 font-mono text-[11px] font-medium tabular-nums ${
              row.score === 100
                ? 'text-emerald-600 dark:text-emerald-400'
                : 'text-amber-600 dark:text-amber-400'
            }`}
          >
            {row.score}%
          </span>
        ) : wordCount > 0 ? (
          <span className="shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground/75">
            {t('languageLearning.listening.dictationWordCount', { count: wordCount })}
          </span>
        ) : null}
      </button>
    </li>
  )
})

export const DictationList = memo(function DictationList({
  cues,
  answers,
  progress,
  playing,
  autoLoop,
  onToggleAutoLoop,
  onTogglePlay,
  onStepRate,
  select,
  update,
}: DictationWorkspaceProps) {
  const { t } = useTranslation()
  const inputRefs = useRef<Array<HTMLInputElement | null>>([])
  const listRef = useRef<HTMLOListElement>(null)
  const advanceTimerRef = useRef<number | undefined>(undefined)

  const [autoAdvance, setAutoAdvance] = useState(true)
  const [filter, setFilter] = useState<FilterMode>('all')
  const [activeSlot, setActiveSlot] = useState(0)
  // Local per-sentence slot values so learners can skip slots and fill words out of order.
  const [slotCache, setSlotCache] = useState<Record<number, string[]>>({})
  // Per-slot check statuses after pressing Check (cleared per-slot on edit).
  const [checkedStatuses, setCheckedStatuses] = useState<{ index: number; statuses: SlotStatus[] }>({
    index: -1,
    statuses: [],
  })
  // Per-slot progressive hints: 1 = first character placeholder, 2 = filled full word.
  const [hintState, setHintState] = useState<{ index: number; levels: Record<number, 1 | 2> }>({
    index: -1,
    levels: {},
  })
  // Keep reference answer visible while editing after clicking "Show answer".
  const [pinnedAnswerIndex, setPinnedAnswerIndex] = useState<number | null>(null)

  const currentIndex = Math.min(Math.max(0, progress.current), Math.max(0, cues.length - 1))
  const cue = cues[currentIndex]
  const answer = answers[currentIndex] ?? ''
  const row = progress.rows[currentIndex] ?? blank
  const isFirst = currentIndex <= 0
  const isLast = currentIndex >= cues.length - 1

  const slotCounts = useMemo(
    () => cues.map((_, i) => wordSlots(answers[i] ?? '').length),
    [answers, cues],
  )
  const slots = useMemo(() => wordSlots(answer), [answer])
  const slotValues = useMemo(() => {
    const cached = slotCache[currentIndex]
    if (cached && cached.length === slots.length) return cached
    return initSlotValues(row, slots.length)
  }, [currentIndex, row, slotCache, slots.length])

  const slotHintLevels = useMemo(
    () => (hintState.index === currentIndex ? hintState.levels : {}),
    [currentIndex, hintState.index, hintState.levels],
  )
  const answerVisible = row.revealed || pinnedAnswerIndex === currentIndex

  const activeStatuses = useMemo<SlotStatus[]>(() => {
    if (checkedStatuses.index === currentIndex && checkedStatuses.statuses.length === slots.length) {
      return checkedStatuses.statuses
    }
    if (row.checked != null && row.checked === row.draft && slots.length > 0) {
      return gradeSlots(slots, slotValues).statuses
    }
    return Array.from({ length: slots.length }, () => 'idle')
  }, [checkedStatuses, currentIndex, row.checked, row.draft, slotValues, slots])

  const filledCount = useMemo(
    () => slotValues.filter(v => v.trim().length > 0).length,
    [slotValues],
  )
  const hasAnyInput = filledCount > 0
  const noWords = slots.length === 0
  const correct = noWords || isRowCorrect(row)
  const done = noWords || correct || row.revealed
  const hasCheckedResult = activeStatuses.some(s => s !== 'idle')
  const wrongCount = activeStatuses.filter(s => s === 'wrong').length
  const missingCount = activeStatuses.filter(s => s === 'missing').length
  const allSlotsHinted = slots.length > 0 && slots.every((_, i) => (slotHintLevels[i] ?? 0) >= 2)

  const focusSlot = useCallback((index: number, selectEnd = true) => {
    const clamped = Math.max(0, Math.min(index, slots.length - 1))
    setActiveSlot(clamped)
    const el = inputRefs.current[clamped]
    if (!el) return
    el.focus({ preventScroll: true })
    if (selectEnd) {
      const len = el.value.length
      try {
        el.setSelectionRange(len, len)
      } catch {
        // Ignore selection errors on unsupported input states.
      }
    }
  }, [slots.length])

  // Focus first empty slot (or slot 0), clear transient cue state, and keep active cue visible when switching sentences.
  useLayoutEffect(() => {
    window.clearTimeout(advanceTimerRef.current)
    setPinnedAnswerIndex(null)
    setCheckedStatuses({ index: -1, statuses: [] })
    const firstEmpty = slotValues.findIndex(v => !v.trim())
    const target = firstEmpty >= 0 ? firstEmpty : 0
    setActiveSlot(target)
    inputRefs.current[target]?.focus({ preventScroll: true })
    listRef.current?.querySelector('[data-current="true"]')?.scrollIntoView?.({
      block: 'nearest',
      behavior: 'smooth',
    })
    // Intentionally run only when switching sentences.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentIndex])

  useEffect(() => () => window.clearTimeout(advanceTimerRef.current), [])

  const stats = useMemo(() => {
    let completed = 0
    let mistakeCount = 0
    let todoCount = 0
    for (let i = 0; i < cues.length; i++) {
      const r = progress.rows[i] ?? blank
      const hasWords = (slotCounts[i] ?? 0) > 0
      const rDone = isRowDone(r, hasWords)
      if (rDone) completed++
      else todoCount++
      if (isRowMistake(r, hasWords)) mistakeCount++
    }
    return {
      completed,
      todoCount,
      mistakeCount,
      allDone: cues.length > 0 && completed === cues.length,
    }
  }, [cues.length, progress.rows, slotCounts])

  const filteredIndices = useMemo(() => {
    const indices: number[] = []
    for (let i = 0; i < cues.length; i++) {
      const r = progress.rows[i] ?? blank
      const hasWords = (slotCounts[i] ?? 0) > 0
      if (filter === 'all') indices.push(i)
      else if (filter === 'todo' && !isRowDone(r, hasWords)) indices.push(i)
      else if (filter === 'mistakes' && isRowMistake(r, hasWords)) indices.push(i)
    }
    return indices
  }, [cues.length, filter, progress.rows, slotCounts])

  const commitSlotValues = useCallback((nextValues: string[], editedIndex?: number, immediate = false) => {
    window.clearTimeout(advanceTimerRef.current)
    setSlotCache(prev => ({ ...prev, [currentIndex]: nextValues }))
    if (editedIndex !== undefined) {
      setCheckedStatuses(prev => {
        if (prev.index !== currentIndex) return prev
        const nextStatuses = [...prev.statuses]
        nextStatuses[editedIndex] = 'idle'
        return { index: currentIndex, statuses: nextStatuses }
      })
    }
    const nextDraft = serializeSlots(nextValues)
    update(currentIndex, { ...row, draft: nextDraft, slots: nextValues, revealed: false }, immediate)
  }, [currentIndex, row, update])

  const findNextSlot = useCallback((fromIndex: number): number | null => {
    if (fromIndex >= slots.length - 1) return null
    if (hasCheckedResult) {
      for (let k = fromIndex + 1; k < slots.length; k++) {
        if (activeStatuses[k] !== 'correct') return k
      }
      return null
    }
    return fromIndex + 1
  }, [activeStatuses, hasCheckedResult, slots.length])

  const handleSlotChange = useCallback((slotIndex: number, rawValue: string, isComposing: boolean) => {
    const next = [...slotValues]
    if (isComposing) {
      next[slotIndex] = rawValue
      commitSlotValues(next, slotIndex)
      return
    }

    const hasWhitespace = /\s/.test(rawValue)
    const isCjkSlot = Boolean(slots[slotIndex]?.isCjk)
    const pieces = hasWhitespace || isCjkSlot ? extractWords(rawValue) : []

    if (pieces.length > 1) {
      let cursor = slotIndex
      for (const word of pieces) {
        if (cursor >= slots.length) break
        next[cursor] = word
        cursor++
      }
      commitSlotValues(next)
      setCheckedStatuses(prev => (prev.index === currentIndex ? { index: -1, statuses: [] } : prev))
      const target = Math.min(cursor, slots.length - 1)
      window.requestAnimationFrame(() => focusSlot(target))
      return
    }

    if (hasWhitespace) {
      const cleaned = rawValue.trim()
      next[slotIndex] = cleaned
      commitSlotValues(next, slotIndex)
      if (cleaned) {
        const nextIdx = findNextSlot(slotIndex)
        if (nextIdx !== null) window.requestAnimationFrame(() => focusSlot(nextIdx, false))
      }
      return
    }

    next[slotIndex] = rawValue
    commitSlotValues(next, slotIndex)

    // Auto-advance for single-character CJK slots once 1 CJK character is committed.
    if (isCjkSlot && pieces.length === 1 && isCjkChar(pieces[0])) {
      const nextIdx = findNextSlot(slotIndex)
      if (nextIdx !== null) window.requestAnimationFrame(() => focusSlot(nextIdx, false))
    }
  }, [commitSlotValues, currentIndex, findNextSlot, focusSlot, slotValues, slots])

  const handleSelect = useCallback((index: number) => {
    window.clearTimeout(advanceTimerRef.current)
    setPinnedAnswerIndex(null)
    setCheckedStatuses({ index: -1, statuses: [] })
    select(index)
  }, [select])

  const handleReplay = useCallback(() => {
    window.clearTimeout(advanceTimerRef.current)
    select(currentIndex)
    focusSlot(activeSlot)
  }, [activeSlot, currentIndex, focusSlot, select])

  const handleCheck = useCallback(() => {
    window.clearTimeout(advanceTimerRef.current)
    if (done) {
      if (!isLast) handleSelect(currentIndex + 1)
      return
    }
    if (!hasAnyInput || !slots.length) return
    const result = gradeSlots(slots, slotValues)
    const nextDraft = serializeSlots(slotValues)
    setPinnedAnswerIndex(null)
    setCheckedStatuses({ index: currentIndex, statuses: result.statuses })
    update(
      currentIndex,
      {
        ...row,
        draft: nextDraft,
        slots: [...slotValues],
        checked: nextDraft,
        score: result.score,
        attempts: row.attempts + 1,
        first_score: row.first_score ?? result.score,
      },
      true,
    )
    if (result.score === 100) {
      if (autoAdvance && !isLast) {
        advanceTimerRef.current = window.setTimeout(() => {
          handleSelect(currentIndex + 1)
        }, 650)
      }
    } else {
      // Jump directly to the first wrong or missing slot so the user can fix it right away.
      const firstIssue = result.statuses.findIndex(s => s === 'wrong' || s === 'missing')
      if (firstIssue >= 0) {
        window.requestAnimationFrame(() => focusSlot(firstIssue))
      }
    }
  }, [autoAdvance, currentIndex, done, focusSlot, handleSelect, hasAnyInput, isLast, row, slotValues, slots, update])

  const handleReveal = useCallback(() => {
    window.clearTimeout(advanceTimerRef.current)
    setPinnedAnswerIndex(currentIndex)
    if (slots.length > 0) {
      setCheckedStatuses({ index: currentIndex, statuses: gradeSlots(slots, slotValues).statuses })
    }
    update(
      currentIndex,
      {
        ...row,
        revealed: true,
        first_score: row.first_score ?? 0,
      },
      true,
    )
    focusSlot(activeSlot)
  }, [activeSlot, currentIndex, focusSlot, row, slotValues, slots, update])

  const handleRetry = useCallback(() => {
    window.clearTimeout(advanceTimerRef.current)
    const empty = Array.from({ length: slots.length }, () => '')
    setSlotCache(prev => ({ ...prev, [currentIndex]: empty }))
    setPinnedAnswerIndex(null)
    setCheckedStatuses({ index: -1, statuses: [] })
    setHintState({ index: currentIndex, levels: {} })
    update(
      currentIndex,
      {
        ...row,
        draft: '',
        slots: empty,
        checked: null,
        score: null,
        revealed: false,
      },
      true,
    )
    window.requestAnimationFrame(() => focusSlot(0, false))
  }, [currentIndex, focusSlot, row, slots.length, update])

  const handleHint = useCallback(() => {
    if (!slots.length) return
    let target = Math.min(activeSlot, slots.length - 1)
    if ((slotHintLevels[target] ?? 0) >= 2) {
      const nextUnrevealed = slots.findIndex((_, i) => (slotHintLevels[i] ?? 0) < 2)
      if (nextUnrevealed < 0) return
      target = nextUnrevealed
    }
    const nextLevel = ((slotHintLevels[target] ?? 0) + 1) as 1 | 2
    setHintState(prev => {
      const levels = prev.index === currentIndex ? { ...prev.levels } : {}
      levels[target] = nextLevel
      return { index: currentIndex, levels }
    })
    if (nextLevel === 2) {
      const next = [...slotValues]
      next[target] = slots[target].raw
      commitSlotValues(next, target)
      const nextEmpty = next.findIndex((v, i) => i > target && !v.trim())
      window.requestAnimationFrame(() => focusSlot(nextEmpty >= 0 ? nextEmpty : target))
    } else {
      focusSlot(target)
    }
  }, [activeSlot, commitSlotValues, currentIndex, focusSlot, slotHintLevels, slotValues, slots])

  const jumpToFirstMistake = useCallback(() => {
    setFilter('mistakes')
    for (let i = 0; i < cues.length; i++) {
      if (isRowMistake(progress.rows[i] ?? blank, (slotCounts[i] ?? 0) > 0)) {
        handleSelect(i)
        return
      }
    }
  }, [cues.length, handleSelect, progress.rows, slotCounts])

  // Handle non-typing dictation shortcuts at window level so clicking toolbar/filter controls doesn't break them or trigger browser Back on Alt+Left.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return
      if (isInsideOverlay(event.target)) return
      if (event.key === 'Escape') {
        event.preventDefault()
        onTogglePlay()
      } else if (event.altKey && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
        event.preventDefault()
        const next = currentIndex + (event.key === 'ArrowLeft' ? -1 : 1)
        if (next >= 0 && next < cues.length) handleSelect(next)
      } else if (
        event.altKey &&
        (event.code === 'BracketLeft' || event.key === '[' || event.code === 'BracketRight' || event.key === ']')
      ) {
        event.preventDefault()
        onStepRate(event.code === 'BracketLeft' || event.key === '[' ? -1 : 1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [cues.length, currentIndex, handleSelect, onStepRate, onTogglePlay])

  if (!cue) return null

  const progressPercent = cues.length ? Math.round((stats.completed / cues.length) * 100) : 0

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Top progress & preference bar */}
      <div className="shrink-0 border-b border-border px-4 py-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-mono font-medium tabular-nums text-foreground">
            {stats.completed} / {cues.length}
          </span>

          <div className="flex flex-wrap items-center gap-1.5">
            <Tooltip label={t('languageLearning.listening.dictationLoopTooltip')}>
              <button
                type="button"
                aria-pressed={autoLoop}
                onClick={onToggleAutoLoop}
                className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors ${
                  autoLoop
                    ? 'bg-primary/10 text-primary'
                    : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                }`}
              >
                <Repeat1 size={12} aria-hidden />
                {t('languageLearning.listening.dictationLoopSentence')}
              </button>
            </Tooltip>
            <Tooltip label={t('languageLearning.listening.dictationAutoNextTooltip')}>
              <button
                type="button"
                aria-pressed={autoAdvance}
                onClick={() => setAutoAdvance(value => !value)}
                className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors ${
                  autoAdvance
                    ? 'bg-primary/10 text-primary'
                    : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                }`}
              >
                <Sparkles size={12} aria-hidden />
                {t('languageLearning.listening.dictationAutoNext')}
              </button>
            </Tooltip>
          </div>
        </div>

        <div
          className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-muted"
          role="progressbar"
          aria-valuenow={stats.completed}
          aria-valuemin={0}
          aria-valuemax={cues.length}
        >
          <div
            className="h-full rounded-full bg-primary transition-[width] duration-300"
            style={{ width: `${progressPercent}%` }}
          />
        </div>
      </div>

      {/* Completion banner */}
      {stats.allDone && (
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-emerald-500/20 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-700 dark:text-emerald-300">
          <span className="flex items-center gap-1.5 font-medium">
            <CheckCircle2 size={14} aria-hidden />
            {t('languageLearning.listening.dictationCompletedSummary', {
              count: cues.length,
            })}
          </span>
          {stats.mistakeCount > 0 && (
            <button
              type="button"
              onClick={jumpToFirstMistake}
              className="shrink-0 rounded-md bg-emerald-600/15 px-2 py-0.5 font-medium hover:bg-emerald-600/25"
            >
              {t('languageLearning.listening.dictationReviewMistakes', { count: stats.mistakeCount })}
            </button>
          )}
        </div>
      )}

      {/* Focused single-sentence workbench */}
      <div className="shrink-0 border-b border-border bg-muted/15 px-5 py-4">
        {/* Sentence header */}
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => {
              onTogglePlay()
              focusSlot(activeSlot)
            }}
            aria-label={t('languageLearning.listening.toggleAudioPlayback')}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-primary px-3 text-xs font-medium text-primary-foreground transition-opacity hover:opacity-90"
          >
            {playing ? <Pause size={14} aria-hidden /> : <Play size={14} fill="currentColor" aria-hidden />}
            <span>{t(playing ? 'languageLearning.listening.dictationPause' : 'languageLearning.listening.dictationPlay')}</span>
          </button>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={isFirst}
              onClick={() => handleSelect(currentIndex - 1)}
              aria-label={t('languageLearning.listening.previousCaption')}
              className="grid size-8 place-items-center rounded-lg bg-primary text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-45"
            >
              <ChevronLeft size={16} aria-hidden />
            </button>
            <button
              type="button"
              disabled={isLast}
              onClick={() => handleSelect(currentIndex + 1)}
              aria-label={t('languageLearning.listening.nextCaption')}
              className="grid size-8 place-items-center rounded-lg bg-primary text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-45"
            >
              <ChevronRight size={16} aria-hidden />
            </button>
          </div>
        </div>

        {/* Direct inline word-slot input area */}
        <div
          className={`mt-3.5 flex max-h-[40vh] min-h-[10rem] flex-col overflow-y-auto rounded-2xl border bg-card px-5 py-6 transition-colors ${
            correct
              ? 'border-emerald-500/60 ring-2 ring-emerald-500/15'
              : 'border-border focus-within:border-primary/60 focus-within:ring-2 focus-within:ring-primary/10'
          }`}
          onClick={e => {
            if (e.target === e.currentTarget) focusSlot(activeSlot)
          }}
        >
          {slots.length === 0 ? (
            <p className="my-auto text-base text-muted-foreground">{answer}</p>
          ) : (
            <div className="my-auto flex flex-wrap items-start gap-x-3 gap-y-4">
              {slots.map((slot, i) => {
                const value = slotValues[i] ?? ''
                const status = activeStatuses[i] ?? 'idle'
                const hintLevel = slotHintLevels[i] ?? 0
                const widthCh = Math.min(
                  Math.max(slot.length, Array.from(value).length, 2) + 2,
                  22,
                )
                const showCorrection = answerVisible && status !== 'correct'

                const inputTone =
                  status === 'correct'
                    ? 'border-emerald-500 bg-emerald-500/8 text-emerald-700 dark:text-emerald-300'
                    : status === 'wrong'
                      ? 'border-rose-500 bg-rose-500/8 text-rose-600 dark:text-rose-400'
                      : status === 'missing'
                        ? 'border-amber-500 border-dashed bg-amber-500/8 text-foreground'
                        : 'border-border/90 bg-transparent text-foreground hover:border-muted-foreground/60 focus:border-primary focus:bg-primary/[0.03]'

                return (
                  <div key={i} className="inline-flex items-start gap-1">
                    {slot.prefix && (
                      <span
                        aria-hidden
                        className="inline-flex h-10 select-none items-center font-mono text-lg text-muted-foreground/75"
                      >
                        {slot.prefix}
                      </span>
                    )}
                    <div className="inline-flex flex-col items-center">
                      <input
                        ref={el => {
                          inputRefs.current[i] = el
                        }}
                        type="text"
                        value={value}
                        placeholder={hintLevel === 1 ? slot.hint : ''}
                        aria-label={`${t('languageLearning.listening.dictation')} #${i + 1}`}
                        spellCheck={false}
                        autoComplete="off"
                        autoCorrect="off"
                        autoCapitalize="off"
                        style={{ width: `${widthCh}ch` }}
                        className={`h-10 border-b-2 px-1.5 text-center font-mono text-lg font-medium outline-none transition-colors placeholder:font-normal placeholder:text-amber-600/80 dark:placeholder:text-amber-400/80 ${inputTone}`}
                        onFocus={() => setActiveSlot(i)}
                        onChange={e => {
                          const native = e.nativeEvent as InputEvent
                          handleSlotChange(i, e.target.value, Boolean(native.isComposing))
                        }}
                        onCompositionEnd={e => {
                          handleSlotChange(i, e.currentTarget.value, false)
                        }}
                        onKeyDown={e => {
                          if (e.nativeEvent.isComposing || e.keyCode === 229) return
                          if (e.key === ' ') {
                            e.preventDefault()
                            if (value.trim()) {
                              const nextIdx = findNextSlot(i)
                              if (nextIdx !== null) focusSlot(nextIdx, false)
                            }
                          } else if (e.key === 'Backspace') {
                            const atStart =
                              e.currentTarget.selectionStart === 0 &&
                              e.currentTarget.selectionEnd === 0
                            if ((!value || atStart) && i > 0) {
                              e.preventDefault()
                              focusSlot(i - 1, true)
                            }
                          } else if (e.key === 'ArrowRight' && !e.altKey) {
                            const atEnd =
                              e.currentTarget.selectionStart === value.length &&
                              e.currentTarget.selectionEnd === value.length
                            if (atEnd && i < slots.length - 1) {
                              e.preventDefault()
                              focusSlot(i + 1, false)
                            }
                          } else if (e.key === 'ArrowLeft' && !e.altKey) {
                            const atStart =
                              e.currentTarget.selectionStart === 0 &&
                              e.currentTarget.selectionEnd === 0
                            if (atStart && i > 0) {
                              e.preventDefault()
                              focusSlot(i - 1, true)
                            }
                          } else if (e.key === 'Enter') {
                            e.preventDefault()
                            if (e.repeat) return
                            if (e.ctrlKey || e.metaKey) handleReveal()
                            else handleCheck()
                          } else if (e.key === 'Tab' && !e.shiftKey) {
                            e.preventDefault()
                            handleReplay()
                          }
                        }}
                      />
                      {showCorrection && (
                        <span className="mt-1 select-text font-mono text-xs font-medium text-emerald-700 dark:text-emerald-300">
                          {slot.raw}
                        </span>
                      )}
                    </div>
                    {slot.suffix && (
                      <span
                        aria-hidden
                        className="inline-flex h-10 select-none items-end pb-1 font-mono text-lg text-muted-foreground/75"
                      >
                        {slot.suffix}
                      </span>
                    )}
                  </div>
                )
              })}
            </div>
          )}

          {/* Compact inline check feedback & reference sentence */}
          {(hasCheckedResult || answerVisible) && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-2 text-xs">
              {hasCheckedResult && row.score != null ? (
                <span
                  role="status"
                  className={`inline-flex items-center gap-1 font-semibold tabular-nums ${
                    row.score === 100
                      ? 'text-emerald-600 dark:text-emerald-400'
                      : 'text-amber-600 dark:text-amber-400'
                  }`}
                >
                  {row.score === 100 && <Check size={13} aria-hidden />}
                  {row.score}%
                  {row.score < 100 && (
                    <span className="ml-1 font-normal text-muted-foreground">
                      {[
                        wrongCount > 0 && t('languageLearning.listening.dictationWrongCount', { count: wrongCount }),
                        missingCount > 0 && t('languageLearning.listening.dictationMissingCount', { count: missingCount }),
                      ].filter(Boolean).join(' · ')}
                    </span>
                  )}
                </span>
              ) : (
                <span className="text-[11px] font-medium text-muted-foreground">
                  {t('languageLearning.listening.dictationReferenceAnswer')}
                </span>
              )}

              {answerVisible && (
                <span className="select-text text-xs text-muted-foreground">{answer}</span>
              )}
            </div>
          )}
        </div>

        {/* Fixed-height primary action row */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            {!done && slots.length > 0 && (
              <button
                type="button"
                disabled={allSlotsHinted}
                onClick={handleHint}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-card px-2.5 font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
              >
                <Lightbulb size={13} aria-hidden />
                {t('languageLearning.listening.dictationHintWord')}
              </button>
            )}
            {!noWords && (answerVisible ? (
              <button
                type="button"
                onClick={handleRetry}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                {t('languageLearning.listening.retryDictation')}
              </button>
            ) : !correct ? (
              <button
                type="button"
                onClick={handleReveal}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <Eye size={13} aria-hidden />
                {t('languageLearning.listening.reveal')}
              </button>
            ) : (
              <button
                type="button"
                onClick={handleRetry}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                {t('languageLearning.listening.retryDictation')}
              </button>
            ))}
          </div>

          <button
            type="button"
            disabled={done ? isLast : !hasAnyInput}
            onClick={handleCheck}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-primary px-3.5 text-xs font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-45"
          >
            {done && isLast
              ? t('languageLearning.listening.dictationFinished')
              : `${t(done ? 'languageLearning.listening.nextCaption' : 'languageLearning.listening.check')} ↵`}
          </button>
        </div>
      </div>

      {/* Compact sentence navigation list with filter tabs */}
      <div className="flex shrink-0 items-center gap-1 border-b border-border px-3 py-1.5 text-xs">
        {(
          [
            ['all', t('languageLearning.listening.dictationFilterAll'), cues.length],
            ['todo', t('languageLearning.listening.dictationFilterTodo'), stats.todoCount],
            ['mistakes', t('languageLearning.listening.dictationFilterMistakes'), stats.mistakeCount],
          ] as const
        ).map(([mode, label, count]) => (
          <button
            key={mode}
            type="button"
            aria-pressed={filter === mode}
            onClick={() => setFilter(mode)}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition-colors ${
              filter === mode
                ? 'bg-muted text-foreground'
                : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground'
            }`}
          >
            <span>{label}</span>
            <span className="font-mono text-[11px] tabular-nums opacity-75">{count}</span>
          </button>
        ))}
      </div>

      <ol
        ref={listRef}
        className={`${styles.captions} min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2.5 py-2`}
      >
        {filteredIndices.length === 0 ? (
          <li className="px-3 py-6 text-center text-xs text-muted-foreground">
            {t(
              filter === 'mistakes'
                ? 'languageLearning.listening.dictationNoMistakes'
                : 'languageLearning.listening.dictationNoTodo',
            )}
          </li>
        ) : (
          filteredIndices.map(index => (
            <CompactCueItem
              key={index}
              index={index}
              timestamp={formatCueTime(cues[index].start_seconds)}
              active={index === currentIndex}
              row={progress.rows[index] ?? blank}
              answer={answers[index] ?? ''}
              onSelect={handleSelect}
            />
          ))
        )}
      </ol>
    </div>
  )
})
