'use client'

import Link from 'next/link'
import { ArrowLeft, ArrowUpRight, ClipboardPenLine, PenLine, X } from 'lucide-react'
import { useRouter } from 'next/navigation'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaTaskInput } from '@/contracts/generated/api'
import { useActiveWorkspaceId } from '@/hooks/useActiveWorkspaceId'
import { writingApi } from './writing/api'
import { LearningShell } from '@/components/learning/LearningShell'
import { LANGUAGE_LEARNING, LANGUAGE_MODULES } from '@/components/learning/surfaces'

const fieldClass = 'w-full rounded-md border border-input bg-background px-3 py-2'
const cefrItems = [
  { value: '', label: '不设等级' },
  { value: 'A1', label: 'A1', detail: '基础' },
  { value: 'A2', label: 'A2', detail: '基础' },
  { value: 'B1', label: 'B1', detail: '独立运用' },
  { value: 'B2', label: 'B2', detail: '独立运用' },
  { value: 'C1', label: 'C1', detail: '熟练运用' },
  { value: 'C2', label: 'C2', detail: '熟练运用' },
]

export default function LanguageLearningPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const workspaceId = useActiveWorkspaceId()
  const api = writingApi(workspaceId)
  const [writingOpen, setWritingOpen] = useState(false)
  const [writingStep, setWritingStep] = useState<'mode' | 'prompt'>('mode')
  const [writingBusy, setWritingBusy] = useState(false)
  const [writingError, setWritingError] = useState('')

  function closeWritingChooser() {
    setWritingOpen(false)
    setWritingStep('mode')
    setWritingError('')
  }

  async function createPromptTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const instructions = String(form.get('instructions') ?? '')
      .split(/\r?\n/u).map(line => line.trim()).filter(Boolean).join('\n')
    const data: SchemaTaskInput = {
      title: String(form.get('title') ?? '').trim(),
      target_language: String(form.get('target_language') ?? '').trim(),
      instructions,
      task_type: String(form.get('task_type') ?? 'custom') as SchemaTaskInput['task_type'],
      level: String(form.get('level') ?? '') as SchemaTaskInput['level'],
    }
    setWritingBusy(true)
    setWritingError('')
    try {
      const task = await api.createTask(data)
      closeWritingChooser()
      router.push(`/learning/language/writing?task=${encodeURIComponent(task.id)}`)
    } catch {
      setWritingError(t('languageWriting.actionError'))
    } finally {
      setWritingBusy(false)
    }
  }
  return (
    <LearningShell
      title={t(LANGUAGE_LEARNING.title)}
      subtitle={t('languageLearning.chooseSkill')}
      icon={LANGUAGE_LEARNING.icon}
      back={false}
    >
      <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        {LANGUAGE_MODULES.map(({ href, title, icon: Icon, accent }) => (
          <li key={href}>
            <Link
              href={href}
              prefetch={false}
              onClick={event => {
                if (href !== `${LANGUAGE_LEARNING.href}/writing`) return
                event.preventDefault()
                setWritingOpen(true)
              }}
              className="group flex h-full items-center gap-4 rounded-2xl border border-border bg-card p-5 text-card-foreground shadow-sm transition-[border-color,box-shadow] hover:border-primary/30 hover:shadow-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring"
            >
              <span className={`inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${accent}`}>
                <Icon size={23} strokeWidth={1.6} aria-hidden />
              </span>
              <span className="min-w-0 flex-1 text-base font-semibold">{t(title)}</span>
              <ArrowUpRight
                size={18}
                aria-hidden
                className="shrink-0 text-muted-foreground transition-colors group-hover:text-foreground"
              />
            </Link>
          </li>
        ))}
      </ul>
      {writingOpen && (
        <div role="dialog" aria-modal="true" aria-labelledby="writing-mode-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-[2px]"
          onMouseDown={event => {
            if (event.target === event.currentTarget) closeWritingChooser()
          }}>
          <div className="w-full max-w-xl rounded-2xl border border-border bg-card p-5 text-card-foreground shadow-2xl sm:p-7">
            <div className="mb-5 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                {writingStep === 'prompt' && <button type="button" className="inline-flex size-9 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted"
                  aria-label={t('languageWriting.backToModes')} onClick={() => setWritingStep('mode')}>
                  <ArrowLeft size={17} aria-hidden />
                </button>}
                <h2 id="writing-mode-title" className="font-serif text-2xl">
                  {writingStep === 'mode' ? t('languageWriting.chooseMode') : t('languageWriting.addTask')}
                </h2>
              </div>
              <button type="button" className="inline-flex size-10 items-center justify-center rounded-lg border border-border text-muted-foreground hover:bg-muted"
                aria-label={t('Close')} onClick={closeWritingChooser}>
                <X size={18} aria-hidden />
              </button>
            </div>
            {writingError && <p role="alert" className="mb-3 text-sm text-destructive">{writingError}</p>}
            {writingStep === 'mode' ? <div className="grid gap-3 sm:grid-cols-2">
              <button type="button" onClick={() => router.push('/learning/language/writing?mode=free')}
                className="grid content-start justify-items-start gap-2 rounded-xl border border-border p-4 text-start transition-colors hover:border-primary/60 hover:bg-muted/40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring">
                <span className="inline-flex size-10 items-center justify-center rounded-xl bg-primary/10 text-primary"><PenLine size={19} aria-hidden /></span>
                <span className="font-medium">{t('languageWriting.freeMode')}</span>
                <span className="text-sm text-muted-foreground">{t('languageWriting.freeInstructions')}</span>
              </button>
              <button type="button" onClick={() => setWritingStep('prompt')}
                className="grid content-start justify-items-start gap-2 rounded-xl border border-border p-4 text-start transition-colors hover:border-primary/60 hover:bg-muted/40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring">
                <span className="inline-flex size-10 items-center justify-center rounded-xl bg-primary/10 text-primary"><ClipboardPenLine size={19} aria-hidden /></span>
                <span className="font-medium">{t('languageWriting.promptMode')}</span>
                <span className="text-sm text-muted-foreground">{t('languageWriting.promptModeDescription')}</span>
              </button>
            </div> : (
              <form className="grid gap-4" onSubmit={createPromptTask}>
                <label>{t('languageWriting.title')}<input className={fieldClass} name="title" required maxLength={200} /></label>
                <label>{t('languageWriting.targetLanguage')}<input className={fieldClass} name="target_language" required maxLength={80} /></label>
                <label>{t('languageWriting.instructions')}<textarea className={fieldClass} name="instructions" required maxLength={20000} rows={4} /></label>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="grid content-start gap-1.5">
                    <span>{t('languageWriting.taskType')}</span>
                    <select className={fieldClass} name="task_type" defaultValue="custom" aria-label={t('languageWriting.taskType')}>
                      {['custom', 'scenario', 'rewrite'].map(type => <option key={type} value={type}>{t(`languageWriting.${type}`)}</option>)}
                    </select>
                  </div>
                  <div className="grid content-start gap-1.5">
                    <span>{t('languageWriting.level')}</span>
                    <select className={fieldClass} name="level" defaultValue="" aria-label={t('languageWriting.level')}>
                      {cefrItems.map(item => <option key={item.value} value={item.value}>{item.label}{item.detail ? ` · ${item.detail}` : ''}</option>)}
                    </select>
                  </div>
                </div>
                <button className="inline-flex w-fit items-center rounded-lg bg-primary px-4 py-2 font-medium text-primary-foreground disabled:opacity-60" disabled={writingBusy}>
                  {t('languageWriting.saveTask')}
                </button>
              </form>
            )}
          </div>
        </div>
      )}
    </LearningShell>
  )
}
