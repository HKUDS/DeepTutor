'use client'

import { useLayoutEffect, useRef, useState } from 'react'
import { Check, CircleCheck, Search, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { readingApi, type ReadingQuiz } from '@/lib/language-reading-api'
import styles from './reading.module.css'

type Action = 'start' | 'answer' | 'next'

function deliveredQuestions(quiz: ReadingQuiz | null) {
  if (!quiz) return []
  const pendingIndex = quiz.questions.findIndex(q => !Object.hasOwn(quiz.answers ?? {}, q.id))
  return pendingIndex === -1 ? quiz.questions : quiz.questions.slice(0, pendingIndex + 1)
}

export function ReadingQuizSection({
  articleId,
  initialQuiz,
  onHighlightEvidence,
  onScrollToEvidence,
  onUpdate,
}: {
  articleId: string
  initialQuiz: ReadingQuiz | null
  onHighlightEvidence: (evidence: string | null, number: number) => void
  onScrollToEvidence: (evidence: string, number: number) => void
  onUpdate: (result: ReadingQuiz) => void
}) {
  const { t } = useTranslation()
  const [quiz, setQuiz] = useState(initialQuiz)
  const [questionId, setQuestionId] = useState(() => deliveredQuestions(initialQuiz).at(-1)?.id)
  const [draftChoicesByQuestionId, setDraftChoicesByQuestionId] = useState<Record<string, number>>(
    {}
  )
  const [pending, setPending] = useState<Action | null>(null)
  const [error, setError] = useState('')
  const section = useRef<HTMLElement>(null)
  const viewed = useRef(questionId)
  const sending = useRef(false)
  const questions = deliveredQuestions(quiz)
  const question = questions.find(q => q.id === questionId)
  const current = questions.at(-1)
  const number = questions.findIndex(q => q.id === questionId) + 1
  const atCurrent = question?.id === current?.id
  const verdict =
    question && quiz?.verdicts && Object.hasOwn(quiz.verdicts, question.id)
      ? quiz.verdicts[question.id]
      : undefined
  const selected =
    question && (verdict ? quiz?.answers?.[question.id] : draftChoicesByQuestionId[question.id])
  const answered = questions.filter(q => Object.hasOwn(quiz?.answers ?? {}, q.id)).length
  const score = t('englishReading.score', { score: quiz?.score ?? 0, total: answered })
  const showCompletion = atCurrent && !!verdict && quiz?.completed

  useLayoutEffect(() => {
    onHighlightEvidence(verdict?.evidence ?? null, number)
  }, [onHighlightEvidence, number, verdict?.evidence])

  function show(id: string, scroll = false) {
    viewed.current = id
    setQuestionId(id)
    setError('')
    if (scroll) {
      section.current?.focus({ preventScroll: true })
      if (section.current) section.current.scrollTop = 0
    }
  }

  async function update(action: Action) {
    if (sending.current) return
    sending.current = true
    setPending(action)
    setError('')
    const origin = viewed.current
    try {
      let result: ReadingQuiz
      if (action === 'start') {
        result = await readingApi.generate(articleId)
      } else {
        if (!quiz || !question) return
        if (action === 'answer') {
          if (selected === undefined) return
          result = await readingApi.answer(articleId, quiz.quiz_id, question.id, selected)
        } else {
          result = await readingApi.next(articleId, quiz.quiz_id, question.id)
        }
      }
      setQuiz(result)
      onUpdate(result)
      // Review stays available while a new question is being prepared.
      const next = deliveredQuestions(result).at(-1)
      if (action !== 'answer' && next && next.id !== origin && viewed.current === origin) {
        show(next.id, true)
      }
    } catch (err) {
      if (viewed.current === origin) setError((err as Error).message)
    } finally {
      sending.current = false
      setPending(null)
    }
  }

  return (
    <section
      ref={section}
      tabIndex={-1}
      className={styles.quiz}
      aria-labelledby="reading-quiz-title"
    >
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="reading-quiz-title" className="text-base font-semibold">
          {t('englishReading.quiz')}
        </h2>
      </header>
      {!quiz && (
        <div className={styles.quizStart}>
          <p className="mb-4 text-sm leading-relaxed text-muted-foreground">
            {t('englishReading.quizHint')}
          </p>
          <Button size="sm" loading={pending === 'start'} onClick={() => update('start')}>
            {t('englishReading.startQuiz')}
          </Button>
        </div>
      )}
      {quiz && question && current && (
        <>
          <nav
            className="mt-4 flex items-start gap-3 border-b border-border pb-3"
            aria-label={t('englishReading.steps')}
          >
            <div className="flex min-w-0 flex-1 flex-wrap gap-1">
              {questions.map((q, index) => {
                const result = Object.hasOwn(quiz.verdicts ?? {}, q.id)
                  ? quiz.verdicts?.[q.id]
                  : undefined
                const label = t('englishReading.stepNumber', { number: index + 1 })
                const status = t(
                  result
                    ? result.correct
                      ? 'englishReading.correct'
                      : 'englishReading.incorrect'
                    : 'englishReading.unanswered'
                )
                return (
                  <button
                    type="button"
                    key={q.id}
                    aria-label={label + ', ' + status}
                    aria-current={q.id === question.id ? 'step' : undefined}
                    className="inline-flex min-h-8 items-center gap-1 rounded-md px-2 text-sm text-muted-foreground hover:bg-muted aria-[current=step]:bg-muted aria-[current=step]:font-semibold aria-[current=step]:text-foreground"
                    onClick={() => show(q.id)}
                  >
                    {label}
                    {result &&
                      (result.correct ? (
                        <Check size={14} aria-hidden />
                      ) : (
                        <X size={14} aria-hidden />
                      ))}
                  </button>
                )
              })}
            </div>
            {!showCompletion && (
              <span role="status" className="shrink-0 py-1.5 text-sm font-medium tabular-nums">
                {score}
              </span>
            )}
          </nav>
          <fieldset key={question.id} className="mt-5" disabled={!!verdict || !!pending}>
            <legend lang="en" className="mb-2 font-medium" tabIndex={-1} data-current-question>
              {question.prompt}
            </legend>
            <div className="grid gap-1">
              {question.choices.map((choice, i) => (
                <label
                  key={i}
                  className={styles.choice}
                  data-correct={verdict?.correct_choice_index === i || undefined}
                >
                  <input
                    type="radio"
                    name={question.id}
                    value={i}
                    checked={selected === i}
                    onChange={() =>
                      setDraftChoicesByQuestionId(previous => ({ ...previous, [question.id]: i }))
                    }
                  />
                  <span lang="en">{choice}</span>
                </label>
              ))}
            </div>
          </fieldset>
          {verdict && (
            <div className="mt-3 space-y-2 text-sm">
              <p role="status" className="font-semibold">
                {t(
                  verdict.correct ? 'englishReading.correctChoice' : 'englishReading.correctAnswer',
                  { answer: question.choices[verdict.correct_choice_index] }
                )}
              </p>
              <p lang="zh" className="leading-relaxed text-muted-foreground">
                {verdict.explanation}
              </p>
            </div>
          )}
          <footer className="mt-4 flex items-center gap-3 last:mb-10">
            {verdict && (
              <Button
                size="sm"
                variant="ghost"
                className="min-w-0 gap-1.5 px-1.5"
                icon={<Search size={14} className="shrink-0" />}
                onClick={() => onScrollToEvidence(verdict.evidence, number)}
              >
                {t('englishReading.evidence')}
              </Button>
            )}
            {!verdict && (
              <Button
                size="sm"
                loading={pending === 'answer'}
                disabled={!!pending || selected === undefined}
                onClick={() => update('answer')}
              >
                {t('englishReading.submit')}
              </Button>
            )}
            {verdict && atCurrent && !showCompletion && (
              <Button
                size="sm"
                disabled={!!pending}
                loading={pending === 'next'}
                onClick={() => update('next')}
              >
                {t('englishReading.nextQuestion')}
              </Button>
            )}
            {verdict && !atCurrent && (
              <Button
                size="sm"
                variant="secondary"
                className="px-2 text-balance"
                onClick={() => show(current.id)}
              >
                {t('englishReading.backToCurrent')}
              </Button>
            )}
          </footer>
          {showCompletion && (
            <section
              className={styles.completion}
              aria-labelledby="reading-complete"
              aria-live="polite"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 id="reading-complete" className="flex items-center gap-2 font-semibold">
                  <CircleCheck size={19} aria-hidden />
                  {t('englishReading.understood')}
                </h3>
                <span className="text-sm font-medium tabular-nums">{score}</span>
              </div>
              <p lang="zh" className="mt-2 text-sm leading-relaxed">
                {quiz.completion_summary}
              </p>
            </section>
          )}
        </>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error}
        </p>
      )}
    </section>
  )
}
