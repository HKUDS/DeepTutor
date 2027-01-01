'use client'

import Link from 'next/link'
import { ArrowLeft, ArrowUpRight, ClipboardPenLine, PenLine, X } from 'lucide-react'
import { useRouter } from 'next/navigation'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaTaskInput } from '@/contracts/generated/api'
import { moduleRouteAvailable, useModules } from '@/hooks/useModules'
import { useActiveWorkspaceId } from '@/hooks/useActiveWorkspaceId'
import { createWritingTask } from '@/lib/writing-tasks-api'
import { scopedUrl } from '@/lib/workspace-scope'
import { notifySessionsChanged } from '@/lib/session-events'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { LearningShell } from '@/components/learning/LearningShell'
import { LANGUAGE_LEARNING, LANGUAGE_MODULES } from '@/components/learning/surfaces'
import { WritingPicker } from './WritingPicker'

const fieldClass = 'w-full rounded-md border border-input bg-background px-3 py-2'
const cefrItems = [
  ['A1', 'languageWriting.cefrBasic'],
  ['A2', 'languageWriting.cefrBasic'],
  ['B1', 'languageWriting.cefrIndependent'],
  ['B2', 'languageWriting.cefrIndependent'],
  ['C1', 'languageWriting.cefrProficient'],
  ['C2', 'languageWriting.cefrProficient'],
] as const

export default function LanguageLearningPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const { modules } = useModules()
  const options = LANGUAGE_MODULES.filter(({ href }) => !modules || moduleRouteAvailable(href, modules))
  const workspaceId = useActiveWorkspaceId()
  const [writingOpen, setWritingOpen] = useState(false)
  const [writingStep, setWritingStep] = useState<'mode' | 'prompt'>('mode')
  const [writingBusy, setWritingBusy] = useState(false)
  const [writingError, setWritingError] = useState('')
  const [promptType, setPromptType] = useState('custom')
  const [promptLevel, setPromptLevel] = useState('')

  function closeWritingChooser() {
    setWritingOpen(false)
    setWritingStep('mode')
    setWritingError('')
    setPromptType('custom')
    setPromptLevel('')
  }

  async function createPromptTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (writingBusy) return
    const form = new FormData(event.currentTarget)
    const instructions = String(form.get('instructions') ?? '')
      .split(/\r?\n/u).map(line => line.trim()).filter(Boolean).join('\n')
    const data: SchemaTaskInput = {
      title: String(form.get('title') ?? '').trim(),
      target_language: String(form.get('target_language') ?? '').trim(),
      instructions,
      task_type: promptType as SchemaTaskInput['task_type'],
      level: (promptLevel || null) as SchemaTaskInput['level'],
    }
    setWritingBusy(true)
    setWritingError('')
    try {
      const task = await createWritingTask(workspaceId, data)
      closeWritingChooser()
      notifySessionsChanged()
      router.push(scopedUrl(`/learning/language/writing?task=${encodeURIComponent(task.id)}`, workspaceId))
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
      action={
        <Link href="/learning/new" className={pageActionClass('secondary')}>
          <ArrowLeft size={14} aria-hidden />
          {t('navigation.createLearning')}
        </Link>
      }
    >
      <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        {options.map(({ href, title, icon: Icon, accent }) => (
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
              <button type="button" onClick={() => router.push(scopedUrl('/learning/language/writing?mode=free', workspaceId))}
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
                    <WritingPicker value={promptType} onChange={setPromptType} floating
                      ariaLabel={t('languageWriting.taskType')} placeholder={t('languageWriting.custom')}
                      items={['custom', 'scenario', 'rewrite'].map(value => ({ value, label: t(`languageWriting.${value}`) }))} />
                  </div>
                  <div className="grid content-start gap-1.5">
                    <span>{t('languageWriting.level')}</span>
                    <WritingPicker value={promptLevel} onChange={setPromptLevel} floating
                      ariaLabel={t('languageWriting.level')} placeholder={t('languageWriting.noLevel')}
                      items={[
                        { value: '', label: t('languageWriting.noLevel') },
                        ...cefrItems.map(([value, detail]) => ({ value, label: value, detail: t(detail) })),
                      ]} />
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
