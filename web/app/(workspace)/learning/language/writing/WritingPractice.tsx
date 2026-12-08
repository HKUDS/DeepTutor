'use client'

import { type FormEvent, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, FileText, Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaAttempt, SchemaMaterial, SchemaSubmission, SchemaTask } from '@/contracts/generated/api'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { randomUuid } from '@/lib/random-uuid'
import { isApiError } from '@/shared/api/errors'
import { writingApi } from './api'
import { MaterialImports } from './MaterialImports'
import { WritingSheet } from './WritingSheet'
import { WritingSelect } from './WritingSelect'

const fieldClass = 'w-full rounded-md border border-input bg-background px-3 py-2'
const buttonClass = pageActionClass('secondary')
const panelClass = 'grid gap-3 rounded-xl border border-border bg-card p-4'
const cefrGroups = [
  { label: 'languageWriting.cefrBasic', levels: ['A1', 'A2'] },
  { label: 'languageWriting.cefrIndependent', levels: ['B1', 'B2'] },
  { label: 'languageWriting.cefrProficient', levels: ['C1', 'C2'] },
] as const

function readField(data: FormData, name: string) {
  return String(data.get(name) ?? '').trim()
}

export function WritingPractice({ workspaceId }: { workspaceId: string }) {
  const { t } = useTranslation()
  const api = useMemo(() => writingApi(workspaceId), [workspaceId])
  const [materials, setMaterials] = useState<SchemaMaterial[]>([])
  const [tasks, setTasks] = useState<SchemaTask[]>([])
  const [task, setTask] = useState<SchemaTask>()
  const [attempt, setAttempt] = useState<SchemaAttempt>()
  const [submissions, setSubmissions] = useState<SchemaSubmission[]>([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(true)
  const [ready, setReady] = useState(false)
  const [loadKey, setLoadKey] = useState(0)
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  const [creating, setCreating] = useState(false)
  const editorRef = useRef<HTMLTextAreaElement>(null)
  const shouldFocusEditor = useRef(false)
  const dirty = attempt !== undefined && draft !== attempt.draft_text

  useEffect(() => {
    let active = true
    Promise.all([api.materials(), api.tasks()]).then(([items, exercises]) => {
      if (!active) return
      setMaterials(items)
      setTasks(exercises)
      setReady(true)
    }).catch(() => {
      if (active) setError('languageWriting.loadError')
    }).finally(() => {
      if (active) setBusy(false)
    })
    return () => { active = false }
  }, [api, loadKey])

  useEffect(() => {
    if (!busy && !creating && attempt && shouldFocusEditor.current) {
      shouldFocusEditor.current = false
      editorRef.current?.focus()
    }
  }, [attempt, busy, creating])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    setStatus('')
    try {
      await action()
    } catch (err) {
      setError(isApiError(err) && err.status === 409
        ? 'languageWriting.conflict'
        : 'languageWriting.actionError')
    } finally {
      setBusy(false)
    }
  }

  async function addMaterial(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    await run(async () => {
      const item = await api.createMaterial({
        title: readField(fields, 'title'),
        language: readField(fields, 'language') || null,
        text: readField(fields, 'text'),
      })
      setMaterials(items => [item, ...items])
      form.reset()
      setStatus('languageWriting.materialSaved')
    })
  }

  async function addTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (dirty) return
    const form = event.currentTarget
    const fields = new FormData(form)
    await run(async () => {
      const item = await api.createTask({
        title: readField(fields, 'title'),
        instructions: readField(fields, 'instructions'),
        target_language: readField(fields, 'target_language'),
        material_id: readField(fields, 'material_id') || null,
        level: (readField(fields, 'level') || null) as SchemaTask['level'],
        task_type: readField(fields, 'task_type') as SchemaTask['task_type'],
      })
      setTasks(items => [item, ...items])
      form.reset()
      setStatus('languageWriting.taskSaved')
      await loadTask(item)
    })
  }

  async function loadTask(item: SchemaTask) {
    const current = await api.openAttempt(item.id)
    const history = await api.submissions(current.id)
    shouldFocusEditor.current = true
    setTask(item)
    setAttempt(current)
    setDraft(current.draft_text)
    setSubmissions(history)
    setCreating(false)
  }

  function openTask(item: SchemaTask) {
    void run(() => loadTask(item))
  }

  function save(submit: boolean) {
    if (!attempt) return
    void run(async () => {
      const current = dirty
        ? await api.saveDraft(attempt.id, { text: draft, version: attempt.draft_version })
        : attempt
      setAttempt(current)
      if (submit) {
        const item = await api.submit(current.id, {
          submission_id: randomUuid(),
          draft_version: current.draft_version,
        })
        setSubmissions(items => [item, ...items.filter(saved => saved.id !== item.id)])
      }
      setStatus(submit ? 'languageWriting.submitted' : 'languageWriting.draftSaved')
    })
  }

  return (
    <div className="grid gap-4">
      {error && <p role="alert" className="text-destructive">{t(error)}</p>}
      {status && <p role="status">{t(status)}</p>}
      {!ready && (busy ? <p role="status">{t('languageWriting.loading')}</p> : (
        <button type="button" className={buttonClass} onClick={() => {
          setBusy(true)
          setError('')
          setLoadKey(key => key + 1)
        }}>{t('languageWriting.retry')}</button>
      ))}
      {ready && (
        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(15rem,19rem)]">
          <div className="min-w-0">
            {task && attempt && !creating ? (
              <WritingSheet
                task={task} draft={draft} submissions={submissions} busy={busy} dirty={dirty}
                editorRef={editorRef} onChange={setDraft} onSave={() => save(false)}
                onSubmit={() => save(true)} onReload={() => openTask(task)} requestFeedback={api.feedback}
              />
            ) : (
              <form
                aria-labelledby="new-writing-task-title"
                className="rounded-2xl border border-border bg-card p-5 sm:p-8"
                onSubmit={addTask}
              >
                <h2 id="new-writing-task-title" className="mb-5 font-serif text-2xl">
                  {t('languageWriting.addTask')}
                </h2>
                <fieldset disabled={busy || dirty} className="grid gap-4">
                  <label>
                    {t('languageWriting.title')}
                    <input className={fieldClass} name="title" required maxLength={200} />
                  </label>
                  <label>
                    {t('languageWriting.targetLanguage')}
                    <input className={fieldClass} name="target_language" required maxLength={80} />
                  </label>
                  <label>
                    {t('languageWriting.instructions')}
                    <textarea className={fieldClass} name="instructions" required maxLength={20000} rows={3} />
                  </label>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <label className="grid min-w-0 content-start gap-1.5">{t('languageWriting.taskType')}
                      <WritingSelect name="task_type" defaultValue="custom">
                        {(['custom', 'scenario', 'rewrite'] as const).map(type =>
                          <option key={type} value={type}>{t(`languageWriting.${type}`)}</option>)}
                      </WritingSelect>
                    </label>
                    <div className="grid min-w-0 content-start gap-1.5">
                      <label htmlFor="writing-level">{t('languageWriting.level')}</label>
                      <WritingSelect id="writing-level" name="level" aria-describedby="writing-level-help">
                        <option value="">{t('languageWriting.noLevel')}</option>
                        {cefrGroups.map(({ label, levels }) => (
                          <optgroup key={label} label={t(label)}>
                            {levels.map(level => <option key={level} value={level}>{level}</option>)}
                          </optgroup>
                        ))}
                      </WritingSelect>
                      <p id="writing-level-help" className="text-xs leading-relaxed text-muted-foreground">
                        {t('languageWriting.levelHelp')}
                      </p>
                    </div>
                  </div>
                  <div className="grid min-w-0 gap-1.5">
                    <label htmlFor="writing-material">{t('languageWriting.material')}</label>
                    <WritingSelect id="writing-material" name="material_id" aria-describedby="writing-material-help">
                      <option value="">{t('languageWriting.none')}</option>
                      {materials.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
                    </WritingSelect>
                    <p id="writing-material-help" className="text-xs leading-relaxed text-muted-foreground">
                      {t('languageWriting.materialHelp')}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button className={pageActionClass()}>{t('languageWriting.saveTask')}</button>
                    {task && (
                      <button type="button" className={buttonClass} onClick={() => setCreating(false)}>
                        {t('Cancel')}
                      </button>
                    )}
                  </div>
                </fieldset>
              </form>
            )}
          </div>
          <aside className="grid min-w-0 gap-4">
            <section className={panelClass}>
              <h2 className="flex items-center gap-2 font-semibold">
                <FileText size={16} aria-hidden /> {t('languageWriting.tasks')}
              </h2>
              {task && !creating && (
                <button type="button" className={buttonClass} disabled={busy || dirty} onClick={() => setCreating(true)}>
                  <Plus size={14} aria-hidden /> {t('languageWriting.addTask')}
                </button>
              )}
              {tasks.length === 0 && <p className="text-sm text-muted-foreground">{t('languageWriting.noTasks')}</p>}
              {dirty && <p className="text-sm text-muted-foreground">{t('languageWriting.unsaved')}</p>}
              <ul className="grid max-h-80 gap-1.5 overflow-auto">
                {tasks.map(item => (
                  <li key={item.id}>
                    <button
                      type="button"
                      className="grid w-full gap-0.5 rounded-lg border border-transparent p-2 text-start hover:bg-muted focus-visible:outline-ring aria-pressed:border-primary/30 aria-pressed:bg-primary/5 disabled:opacity-60"
                      disabled={busy || dirty}
                      aria-pressed={!creating && task?.id === item.id}
                      onClick={() => openTask(item)}
                    >
                      <span dir="auto" className="break-words text-sm font-medium">{item.title}</span>
                      <span dir="auto" className="break-words text-xs text-muted-foreground">{item.target_language}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
            <details className="group rounded-xl border border-border bg-card p-4">
              <summary className="flex cursor-pointer list-none items-center justify-between font-semibold">
                <h2>{t('Materials')}</h2>
                <ChevronDown size={16} aria-hidden className="transition-transform group-open:rotate-180" />
              </summary>
              <div className="mt-4 grid gap-3">
                <h3 className="text-sm font-medium">{t('languageWriting.addMaterial')}</h3>
                <form onSubmit={addMaterial}>
                  <fieldset disabled={busy} className="grid gap-3">
                    <label>{t('languageWriting.title')}<input className={fieldClass} name="title" required maxLength={200} /></label>
                    <label>{t('languageWriting.materialLanguage')}<input className={fieldClass} name="language" maxLength={80} /></label>
                    <label>{t('languageWriting.materialText')}<textarea className={fieldClass} name="text" required maxLength={20000} rows={4} /></label>
                    <button className={buttonClass}>{t('languageWriting.saveMaterial')}</button>
                  </fieldset>
                </form>
                <MaterialImports api={api} onImport={item => {
                  setMaterials(items => [item, ...items])
                  setStatus('languageWriting.materialSaved')
                }} />
              </div>
            </details>
          </aside>
        </div>
      )}
    </div>
  )
}
