'use client'

import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useRouter } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { Loader2, Plus, X } from 'lucide-react'
import { PageHeader, pageActionClass } from '@/components/layout/FeaturePage'
import { questionBankRoute } from '@/lib/learning-routes'
import { getNotebookEntry, type NotebookEntry } from '@/lib/notebook-api'
import { notify } from '@/lib/notifications'
import {
  createBankQuestion,
  updateBankQuestion,
  PracticeRequestError,
  type BankQuestionInput,
} from '@/lib/practice-api'
import { choiceAnswerKeys, editorType } from '@/lib/question-editor'

const field =
  'block w-full min-w-0 rounded-lg border border-border bg-background p-2.5 text-sm font-normal outline-none focus:border-primary focus:ring-1 focus:ring-primary'
const label = 'block min-w-0 space-y-1.5 text-sm font-medium'

export default function QuestionEditor({
  entryId,
  mistakesOnly = false,
}: {
  entryId?: number
  mistakesOnly?: boolean
}) {
  const { t } = useTranslation()
  const router = useRouter()
  const [entry, setEntry] = useState<NotebookEntry>()
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (entryId === undefined) return
    let current = true
    getNotebookEntry(entryId).then(
      value => {
        if (current) setEntry(value)
      },
      err => {
        if (current) setError(err instanceof Error ? err.message : String(err))
      }
    )
    return () => {
      current = false
    }
  }, [entryId, revision])

  function reload() {
    setEntry(undefined)
    setError('')
    setRevision(value => value + 1)
  }
  function close() {
    router.replace(
      questionBankRoute(mistakesOnly ? new URLSearchParams({ view: 'mistakes' }) : undefined)
    )
  }
  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader title={entryId === undefined ? t('New question') : t('Edit question')} />
      {error ? (
        <div role="alert" className="space-y-4">
          <p className="text-sm text-destructive">{error}</p>
          <div className="flex gap-2">
            <button type="button" className={pageActionClass('secondary')} onClick={close}>
              {t('Back to library')}
            </button>
            <button type="button" className={pageActionClass()} onClick={reload}>
              {t('Retry')}
            </button>
          </div>
        </div>
      ) : entryId !== undefined && entry?.id !== entryId ? (
        <p role="status" className="text-sm text-muted-foreground">
          {t('Loading…')}
        </p>
      ) : (
        <QuestionForm entry={entry} onClose={close} onReload={reload} />
      )}
    </div>
  )
}

function QuestionForm({
  entry,
  onClose,
  onReload,
}: {
  entry?: NotebookEntry
  onClose: () => void
  onReload: () => void
}) {
  const { t } = useTranslation()
  const initial = editorType(entry)
  const [kind, setKind] = useState(initial)
  const choice = kind === 'single_choice' || kind === 'multi_choice'
  const multiple = kind === 'multi_choice'
  const [options, setOptions] = useState<Record<string, string>>(() =>
    choice && entry && Object.keys(entry.options || {}).length ? entry.options : { A: '', B: '' }
  )
  const [answers, setAnswers] = useState(() =>
    choice ? choiceAnswerKeys(entry?.correct_answer || '', options, multiple) : []
  )
  const [truth, setTruth] = useState(() => {
    if (initial !== 'true_false') return ''
    const raw = entry?.correct_answer?.trim().toLowerCase() || ''
    if (['true', 't', '对', '正确', '是', 'yes', '1'].includes(raw)) return 'T'
    if (['false', 'f', '错', '错误', '否', 'no', '0'].includes(raw)) return 'F'
    return ''
  })
  const [answer, setAnswer] = useState(() =>
    choice || initial === 'true_false' ? '' : entry?.correct_answer || ''
  )
  const [tags, setTags] = useState(() => entry?.categories?.map(tag => tag.name) || [])
  const [newTag, setNewTag] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const pending = useRef(false)
  // A save from a previous question/workspace must not navigate the new one.
  useEffect(
    () => () => {
      pending.current = false
    },
    []
  )
  const keys = Object.keys(options)
  const nextKey = [...'ABCDEFGHIJ'].find(key => !keys.includes(key))
  const optionalAnswer = entry && !entry.correct_answer.trim()

  function withNewTags() {
    const names = newTag
      .split(/[,;，；]/)
      .map(name => name.trim())
      .filter(Boolean)
    return [...new Set([...tags, ...names])]
  }
  function addTags() {
    setTags(withNewTags())
    setNewTag('')
  }
  function toggleAnswer(key: string) {
    if (!multiple) setAnswers([key])
    else
      setAnswers(answers.includes(key) ? answers.filter(item => item !== key) : [...answers, key])
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending.current) return
    const form = new FormData(event.currentTarget)
    const text = (name: string) => String(form.get(name) ?? '').trim()
    const correct = choice ? answers.join(',') : kind === 'true_false' ? truth : answer.trim()
    if (
      choice &&
      (keys.length < 2 ||
        keys.some(key => !options[key].trim()) ||
        (!optionalAnswer && !answers.length) ||
        (!multiple && answers.length > 1))
    ) {
      setError(t('Enter at least two options and select the correct answer.'))
      return
    }
    if (!text('question') || (!optionalAnswer && !correct)) {
      setError(t('Enter a question and a correct answer.'))
      return
    }
    const allTags = withNewTags()
    if (allTags.length > 20 || allTags.some(tag => tag.length > 100)) {
      setError(t('Use up to 20 tags of 100 characters each.'))
      return
    }
    // Legacy generators sometimes put several answers on a "choice" question.
    // The practice UI needs the multi-select type to allow every correct pick.
    const preserveType =
      entry && kind === initial && (!multiple || entry.question_type === 'multiple_select')
    const payload: BankQuestionInput = {
      question: text('question'),
      question_type: preserveType && entry.question_type ? entry.question_type : kind,
      options: choice ? options : {},
      correct_answer:
        preserveType && kind === 'true_false' && entry.question_type === 'concept' && truth
          ? String(truth === 'T')
          : correct,
      explanation: text('explanation'),
      difficulty: text('difficulty'),
      tags: allTags,
      ...(entry ? { updated_at: entry.updated_at } : {}),
    }
    pending.current = true
    setBusy(true)
    setError('')
    try {
      if (entry) await updateBankQuestion(entry.id, payload)
      else await createBankQuestion(payload)
      if (!pending.current) return
      notify(t('Question saved'), { tone: 'success' })
      onClose()
    } catch (err) {
      pending.current = false
      setBusy(false)
      setConflict(!!entry && err instanceof PracticeRequestError && err.status === 409)
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <form onSubmit={submit} className="rounded-2xl border border-border bg-card p-4 sm:p-6">
      <fieldset disabled={busy} className="min-w-0 space-y-5">
        <div className="dt-page-grid dt-page-grid-2">
          <label className={label}>
            <span>{t('Question type')}</span>
            <select
              className={field}
              value={kind}
              onChange={event => {
                const next = event.target.value as typeof kind
                if (next === 'single_choice' && answers.length > 1) setAnswers([])
                setKind(next)
                setError('')
              }}
            >
              <option value="short_answer">{t('Short Answer')}</option>
              <option value="single_choice">{t('Single Choice')}</option>
              <option value="multi_choice">{t('Multiple Select')}</option>
              <option value="true_false">{t('True or False')}</option>
              <option value="fill_blank">{t('Fill in the Blank')}</option>
              {initial === 'coding' && <option value="coding">{t('Coding')}</option>}
              {initial === 'written' && <option value="written">{t('Written Answer')}</option>}
            </select>
          </label>
          <label className={label}>
            <span>{t('Difficulty')}</span>
            <select className={field} name="difficulty" defaultValue={entry?.difficulty || ''}>
              <option value="">{t('None')}</option>
              <option value="easy">{t('Easy')}</option>
              <option value="medium">{t('Medium')}</option>
              <option value="hard">{t('Hard')}</option>
              {entry?.difficulty && !['easy', 'medium', 'hard'].includes(entry.difficulty) && (
                <option value={entry.difficulty}>{entry.difficulty}</option>
              )}
            </select>
          </label>
        </div>
        <label className={label}>
          <span>{t('Question')}</span>
          <textarea
            className={field}
            name="question"
            defaultValue={entry?.question}
            rows={4}
            maxLength={20000}
            required
          />
        </label>
        {choice ? (
          <fieldset className="min-w-0 space-y-2.5">
            <legend className="text-sm font-medium">
              {multiple ? t('Select all correct answers') : t('Choose the correct answer.')}
            </legend>
            {keys.map(key => (
              <div key={key} className="flex min-w-0 items-center gap-2">
                <label className="flex max-w-[30%] cursor-pointer items-center gap-2 py-2 text-sm font-medium">
                  <input
                    type={multiple ? 'checkbox' : 'radio'}
                    name="selection"
                    value={key}
                    aria-label={t('Answer: {{label}}', { label: key })}
                    checked={answers.includes(key)}
                    onChange={() => toggleAnswer(key)}
                    className="h-4 w-4 shrink-0 accent-primary"
                  />
                  <span className="truncate">{key}</span>
                </label>
                <textarea
                  rows={1}
                  className={field}
                  maxLength={20000}
                  required
                  aria-label={t('Option {{key}}', { key })}
                  value={options[key]}
                  onChange={event => setOptions({ ...options, [key]: event.target.value })}
                />
                <button
                  type="button"
                  className="shrink-0 rounded-lg p-2 text-muted-foreground hover:bg-muted disabled:opacity-30"
                  aria-label={t('Remove option {{key}}', { key })}
                  disabled={keys.length <= 2}
                  onClick={() => {
                    const remaining = { ...options }
                    delete remaining[key]
                    setOptions(remaining)
                    setAnswers(answers.filter(item => item !== key))
                  }}
                >
                  <X size={16} />
                </button>
              </div>
            ))}
            {nextKey && keys.length < 10 && (
              <button
                type="button"
                className={pageActionClass('secondary')}
                onClick={() => setOptions({ ...options, [nextKey]: '' })}
              >
                <Plus size={15} /> {t('Add option')}
              </button>
            )}
          </fieldset>
        ) : kind === 'true_false' ? (
          <fieldset className="flex gap-5">
            <legend className="mb-2 text-sm font-medium">{t('Correct answer')}</legend>
            {['T', 'F'].map(value => (
              <label key={value} className="flex cursor-pointer items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="truth"
                  value={value}
                  checked={truth === value}
                  onChange={() => setTruth(value)}
                  className="h-4 w-4 accent-primary"
                />
                {value === 'T' ? t('True') : t('False')}
              </label>
            ))}
          </fieldset>
        ) : (
          <label className={label}>
            <span>{t('Correct answer')}</span>
            <textarea
              className={field}
              rows={3}
              maxLength={20000}
              required={!optionalAnswer}
              value={answer}
              onChange={event => setAnswer(event.target.value)}
            />
          </label>
        )}
        <label className={label}>
          <span>{t('Explanation')}</span>
          <textarea
            className={field}
            name="explanation"
            defaultValue={entry?.explanation}
            rows={3}
            maxLength={20000}
          />
        </label>
        <div className="space-y-2">
          <label htmlFor="question-tags" className={label}>
            {t('Tags')}
          </label>
          <div className="flex gap-2">
            <input
              id="question-tags"
              value={newTag}
              placeholder={t('New tag…')}
              className={field}
              onChange={event => setNewTag(event.target.value)}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  addTags()
                }
              }}
            />
            <button
              type="button"
              disabled={!newTag.trim()}
              onClick={addTags}
              className={pageActionClass('secondary') + ' shrink-0'}
            >
              {t('Add tag')}
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            {tags.map(tag => (
              <button
                key={tag}
                type="button"
                className="inline-flex max-w-full items-center gap-1 rounded-full bg-muted px-2.5 py-1 text-xs hover:text-destructive"
                aria-label={t('Remove tag') + ' ' + tag}
                onClick={() => setTags(tags.filter(name => name !== tag))}
              >
                <span className="truncate">{tag}</span>
                <X size={14} className="shrink-0" />
              </button>
            ))}
          </div>
        </div>
        {error && (
          <div role="alert" className="rounded-lg bg-destructive/5 p-3 text-sm text-destructive">
            {error}
            {conflict && (
              <button type="button" className="ml-2 underline" onClick={onReload}>
                {t('Reload question')}
              </button>
            )}
          </div>
        )}
        <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-4">
          <button type="button" onClick={onClose} className={pageActionClass('secondary')}>
            {t('Cancel')}
          </button>
          <button type="submit" className={pageActionClass()}>
            {busy && <Loader2 size={15} className="animate-spin" />}
            {busy ? t('Saving…') : entry ? t('Save changes') : t('Save')}
          </button>
        </div>
      </fieldset>
    </form>
  )
}
