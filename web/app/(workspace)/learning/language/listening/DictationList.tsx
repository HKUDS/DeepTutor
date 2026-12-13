import { memo, useLayoutEffect, useMemo, useRef, type ReactNode } from 'react'
import { RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue, SchemaDictationAttempt, SchemaDictationProgress } from '@/contracts/generated/api'
import { grade, remainingMarks, type Mark } from './dictation'
import { formatCueTime } from './media'
import { blank } from './useDictation'
import styles from './listening.module.css'

type Actions = {
  select: (index: number) => void
  update: (index: number, row: SchemaDictationAttempt, immediate?: boolean) => void
}

function feedback(text: string, marks: Mark[]) {
  const parts: ReactNode[] = []
  let cursor = 0
  for (const { start, end, kind } of marks) {
    if (start < cursor) continue
    parts.push(text.slice(cursor, start))
    parts.push(<span key={parts.length} data-mark={kind}>{text.slice(start, end)}</span>)
    cursor = end
  }
  parts.push(text.slice(cursor))
  return parts
}

const DictationRow = memo(function DictationRow({ index, timestamp, active, last, row, answer, actions }: {
  index: number; timestamp: string; active: boolean; last: boolean
  row: SchemaDictationAttempt; answer: string; actions: Actions
}) {
  const { t } = useTranslation()
  const field = useRef<HTMLTextAreaElement>(null)
  const { draft, checked, revealed } = row
  const result = useMemo(() => checked == null ? undefined : grade(answer, checked), [answer, checked])
  const correct = checked === draft && result?.score === 100
  const done = correct || revealed
  const marks = result && checked != null ? remainingMarks(result.marks, checked, draft) : []
  const label = t('languageLearning.listening.dictation')
  const focus = () => field.current?.focus({ preventScroll: true })

  useLayoutEffect(() => {
    if (!active) return
    field.current?.focus({ preventScroll: true })
    field.current?.closest('li')?.scrollIntoView?.({ block: 'nearest' })
  }, [active])

  function check() {
    if (done) {
      if (!last) actions.select(index + 1)
      return
    }
    if (!draft.trim()) return
    const score = grade(answer, draft)?.score
    actions.update(index, { ...row, checked: draft, score, attempts: row.attempts + 1,
      first_score: row.first_score ?? score }, true)
    focus()
  }

  function reveal() {
    actions.update(index, { ...row, revealed: true, first_score: row.first_score ?? 0 }, true)
    focus()
  }

  function replay() {
    actions.select(index)
    focus()
  }

  return (
    <li className="flex items-start gap-3 py-2" data-current={active}>
      <button className="mt-2 rounded-md bg-muted px-1.5 py-0.5 font-mono text-sm tabular-nums hover:text-primary"
        type="button" onClick={replay}>{timestamp}</button>
      <div className="min-w-0 flex-1">
        <div className={styles.dictationField} data-active={active} data-correct={correct}>
          <div aria-hidden="true">{feedback(draft, marks)}{'\u200b'}</div>
          <textarea ref={field} rows={1} aria-label={label + ' ' + timestamp} value={draft}
            spellCheck={false} autoComplete="off" autoCorrect="off" autoCapitalize="off" maxLength={16384}
            onFocus={() => { if (!active) actions.select(index) }}
            onChange={e => actions.update(index, { ...row, draft: e.target.value, revealed: false })}
            onKeyDown={e => {
              if (e.nativeEvent.isComposing || e.keyCode === 229) return
              if (e.key === 'Enter') {
                e.preventDefault()
                if (e.repeat) return
                if (e.ctrlKey || e.metaKey) reveal()
                else check()
              } else if (e.key === 'Tab' && !e.shiftKey) {
                e.preventDefault()
                replay()
              } else if (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
                e.preventDefault()
                actions.select(index + (e.key === 'ArrowLeft' ? -1 : 1))
              }
            }}
          />
        </div>
        {revealed && <p className="mt-1 select-text text-sm text-muted-foreground">{answer}</p>}
        {result === null && checked === draft && <p role="alert">{t('languageLearning.listening.tooLong')}</p>}
        <div className="flex flex-wrap items-center justify-end gap-2 text-xs text-muted-foreground">
          <span role="status" className="mr-auto tabular-nums">
            {result && checked === draft && (correct ? '✓ ' : '') + result.score + '%'}
          </span>
          {active && <>
            <button type="button" className="my-1 inline-flex items-center gap-1 p-1 hover:text-primary" onClick={replay}>
              <RotateCcw size={13} />{t('languageLearning.listening.replay')}
            </button>
            {revealed ?
              <button type="button" onClick={() => {
                actions.update(index, { ...row, draft: '', checked: null, score: null, revealed: false })
                focus()
              }}>{t('languageLearning.listening.retryDictation')}</button> :
              !correct && <button type="button" className="hover:text-primary" onClick={reveal}>
                {t('languageLearning.listening.reveal')}
              </button>}
            {!(done && last) && <button type="button" className="rounded-lg bg-primary px-3 py-1.5 text-primary-foreground disabled:opacity-50"
              disabled={!done && !draft.trim()} onClick={check}>
              {t(done ? 'languageLearning.listening.nextCaption' : 'languageLearning.listening.check')} ↵
            </button>}
          </>}
        </div>
      </div>
    </li>
  )
})

export const DictationList = memo(function DictationList({ cues, answers, progress, select, update }: Actions & {
  cues: readonly SchemaCaptionCue[]; answers: string[]; progress: SchemaDictationProgress
}) {
  const { t } = useTranslation()
  const list = useRef<HTMLOListElement>(null)
  const timer = useRef<number | undefined>(undefined)
  const handlers = useRef({ select, update })
  useLayoutEffect(() => { handlers.current = { select, update } }, [select, update])
  const actions = useMemo<Actions>(() => ({
    select: index => handlers.current.select(index),
    update: (...args) => handlers.current.update(...args),
  }), [])
  useLayoutEffect(() => () => window.clearTimeout(timer.current), [])
  function deferFollow() {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      if (list.current?.contains(document.activeElement) && document.activeElement?.tagName === 'TEXTAREA') return
      list.current?.querySelector('[data-current=true]')?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
    }, 3000)
  }
  const rows = Object.values(progress.rows)
  const attempted = rows.filter(row => row.first_score != null)
  const accuracy = attempted.filter(row => row.first_score === 100).length / attempted.length
  const count = rows.filter(row => row.revealed || (row.checked === row.draft && row.score === 100)).length
  return <>
    <div className="flex justify-between px-4 py-2 text-xs text-muted-foreground tabular-nums">
      <span>{count} / {cues.length}</span>
      <span>{t('languageLearning.listening.firstTry')} {attempted.length ? Math.round(accuracy * 100) + '%' : '—'}</span>
    </div>
    <progress className="h-1 w-full accent-primary" value={count} max={cues.length} />
    <ol ref={list} onWheel={deferFollow} onTouchMove={deferFollow}
      className={styles.captions + ' min-h-0 flex-1 overflow-y-auto px-4 py-2'}>
      {cues.map((cue, index) => <DictationRow key={index} index={index} timestamp={formatCueTime(cue.start_seconds)}
        active={index === progress.current} last={index === cues.length - 1} answer={answers[index]}
        row={progress.rows[index] ?? blank} actions={actions} />)}
    </ol>
  </>
})
