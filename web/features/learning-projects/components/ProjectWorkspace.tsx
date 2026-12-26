'use client'

import { useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import {
  Archive, ArchiveRestore, BookOpen, Check, CheckCircle2, ChevronDown,
  ChevronRight, History, Loader2, MessageCircle, RefreshCw, Workflow,
} from 'lucide-react'
import { projectsApi, type LearningProject, type Milestone } from '@/lib/learning-projects-api'
import { masteryTopicRoute, READING_HOME } from '@/lib/learning-routes'
import { navigateTask, scopedUrl } from '@/lib/workspace-scope'
import { setPendingPrompt } from '@/lib/pending-prompt'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import { useModules } from '@/hooks/useModules'

type Run = (save: () => Promise<LearningProject>) => void
type Controls = { project: LearningProject; busy: boolean; run: Run }

export function ProjectWorkspace({ project, run, busy }: Controls) {
  const { t } = useTranslation()
  const [preview, setPreview] = useState('')
  const [showPlan, setShowPlan] = useState(false)
  const [update, setUpdate] = useState(project.update)
  const [progress, setProgress] = useState(project.use_progress)
  const attempts = project.attempts ?? []
  const completed = attempts.filter(a => a.passed).length
  const total = project.milestones.length
  const next = project.milestones[completed]
  const selected = project.milestones.find(s => s.id === preview) ?? next ?? project.milestones[total - 1]
  const canSubmit = !project.archived && selected.id === next?.id
  const currentIndex = project.milestones.indexOf(selected)
  const last = attempts.at(-1)
  const subjectProgress = project.subjects.map(subject => {
    const related = project.milestones.filter(m => m.subjects.includes(subject.name))
    const passed = related.filter(m => attempts.some(a => a.passed && a.milestone_id === m.id))
    return { ...subject, total: related.length, completed: passed.length }
  })

  return (
    <>
      <div className="lp-actions mb-4">
        <div className="flex flex-wrap items-center gap-3">
          <progress aria-label={t('projects.progress')} value={completed} max={total} />
          <strong className="tabular-nums">{Math.round(100 * completed / total)}%</strong>
          <span className="lp-note">{t('projects.passedCount', { done: completed, total })}</span>
        </div>
        <div className="flex flex-wrap gap-2">
          {next && !project.archived && (
            <button type="button" className="lp-button" disabled={busy}
              aria-expanded={showPlan} onClick={() => setShowPlan(value => !value)}>
              <RefreshCw size={14} />{t('projects.replan')}
            </button>
          )}
          <button type="button" className="lp-button" disabled={busy}
            onClick={() => run(() => projectsApi.archive(project.id, { revision: project.revision, archived: !project.archived }))}>
            {project.archived ? <ArchiveRestore size={14} /> : <Archive size={14} />}
            {t(project.archived ? 'projects.restore' : 'projects.archive')}
          </button>
        </div>
      </div>
      {showPlan && next && !project.archived && (
        <form className="lp-plan mb-5" onSubmit={event => {
          event.preventDefault()
          run(async () => {
            const result = await projectsApi.replan(project.id, {
              revision: project.revision, use_progress: progress, update,
            })
            setPreview('')
            setShowPlan(false)
            return result
          })
        }}>
          <div className="lp-heading">{t('projects.adjust')}</div>
          {!project.example && (
            <textarea rows={2} value={update} className="lp-input" disabled={busy} maxLength={1200}
              aria-label={t('projects.update')} placeholder={t('projects.update')}
              onChange={event => setUpdate(event.target.value)} />
          )}
          <div className="lp-actions">
            <label className="lp-toggle">
              <input type="checkbox" checked={progress} disabled={busy}
                onChange={event => setProgress(event.target.checked)} />
              {t('projects.useProgress')}
            </label>
            <button type="submit" className="lp-button lp-primary" disabled={busy}>
              {busy && <Loader2 className="motion-safe:animate-spin" size={15} />}
              {t(busy ? 'projects.planning' : 'projects.apply')}
            </button>
          </div>
          <p className="lp-note mt-2">{t(project.example ? 'projects.localReplan' : 'projects.replanNotice')}</p>
        </form>
      )}
      {!next && <p className="lp-success" role="status"><CheckCircle2 size={17} />{t('projects.finished')}</p>}
      {project.archived && <p className="lp-note mb-4">{t('projects.readOnly')}</p>}
      {last?.passed && next && !preview && (
        <div className="lp-success" role="status">
          <CheckCircle2 size={16} /> <div><strong>{last.title}</strong> · {last.feedback}</div>
        </div>
      )}
      <div className="lp-columns">
        <div>
          <h2 className="lp-heading">{t('projects.steps')}</h2>
          <ol className="lp-steps">
            {project.milestones.map((step, index) => (
              <li key={step.id}>
                <button type="button" className="lp-step" aria-pressed={selected.id === step.id} disabled={busy}
                  onClick={() => setPreview(step.id === next?.id ? '' : step.id)}>
                  <span className={index < completed ? 'lp-complete' : ''}>
                    {index < completed ? <Check size={16} /> : <span>{index + 1}</span>}
                  </span>
                  <span className="min-w-0">
                    <span className="block font-medium">{step.title}</span>
                    <span className="lp-note">{t(index < completed ? 'projects.passed' : index === completed ? 'projects.current' : 'projects.later')}</span>
                  </span>
                  {selected.id === step.id && <ChevronRight className="ms-auto shrink-0" size={15} />}
                </button>
              </li>
            ))}
          </ol>
          <details className="lp-details">
            <summary><Workflow size={16} />{t('projects.subjects')}<ChevronDown size={14} /></summary>
            {subjectProgress.map(subject => (
              <div key={subject.name} className="mb-4">
                <div className="flex items-center justify-between gap-2">
                  <strong>{subject.name}</strong>
                  <span className="lp-note tabular-nums">{subject.completed} / {subject.total}</span>
                </div>
                <p className="mt-1">{subject.role}</p>
                <p className="lp-note mt-1">{subject.starting_point}</p>
              </div>
            ))}
          </details>
          <ProgressSources project={project} />
        </div>
        <div className="min-w-0">
          <section className="lp-work">
            <div className="lp-note mb-2">{t('projects.stage', { number: currentIndex + 1, total })}</div>
            <h2 className="text-xl font-semibold">{selected.title}</h2>
            <div className="lp-transfer">
              <div className="lp-accent flex items-center gap-2 font-semibold">
                <Workflow size={17} className="shrink-0" />{selected.subjects.join(' × ')}
              </div>
              <p className="mt-1">{selected.connection}</p>
            </div>
            {project.subjects.filter(subject =>
              selected.subjects.includes(subject.name) &&
              !project.milestones.slice(completed, currentIndex).some(step => step.subjects.includes(subject.name)) &&
              currentIndex >= completed
            ).map(subject => (
              <p key={subject.name} className="lp-note mb-2">
                <strong>{subject.name}</strong> · {subject.starting_point}
              </p>
            ))}
            <h3 className="mt-4 font-semibold">{t('projects.task')}</h3>
            <p className="mt-1 whitespace-pre-wrap">{selected.task}</p>
            <h3 className="mt-4 font-semibold">{t('projects.criteria')}</h3>
            <p className="mt-1 whitespace-pre-wrap">{selected.criteria}</p>
            {next && <div hidden={!canSubmit}>
              <SubmissionForm key={next.id} step={next} project={project} busy={busy} run={run} />
            </div>}
            {!canSubmit && !project.archived && currentIndex >= completed && (
              <p className="lp-note mt-4">{t('projects.locked')}</p>
            )}
          </section>
          {attempts.length > 0 && (
            <details className="lp-details">
              <summary><History size={16} />{t('projects.history')}<ChevronDown size={14} /></summary>
              {[...attempts].reverse().map((attempt, index) => (
                <article key={index} className="mb-5">
                  <h3 className="font-semibold">{attempt.title} · {t(attempt.passed ? 'projects.passed' : 'projects.revise')}</h3>
                  <p className="lp-note">{new Date(attempt.submitted_at * 1000).toLocaleString()}</p>
                  <pre className="my-2 whitespace-pre-wrap rounded-lg bg-muted p-3 text-xs">{attempt.work}</pre>
                  <p>{attempt.answer}</p>
                  <p className="lp-note mt-1">{attempt.feedback}</p>
                </article>
              ))}
            </details>
          )}
        </div>
      </div>
    </>
  )
}

function ProgressSources({ project }: { project: LearningProject }) {
  const { t } = useTranslation()
  const { snapshot } = project
  const topics = snapshot.topics ?? []
  const labels = [...(snapshot.journal ?? []), ...(snapshot.tasks ?? [])]
  const { available } = useModules()
  return (
    <details className="lp-details">
      <summary><BookOpen size={16} />{t('projects.sources')}<ChevronDown size={14} /></summary>
      <p>{project.prompt}</p>
      {project.update && <p className="mt-2">{project.update}</p>}
      {topics.map(topic => (
        <div key={topic.path_id} className="my-3">
          <div className="font-medium">
            {available('/learning/mastery') ? (
              <Link className="underline" href={scopedUrl(masteryTopicRoute(topic.path_id))}>{topic.name}</Link>
            ) : topic.name}
          </div>
          <p className="lp-note">{t('projects.assessed', { done: topic.assessed, total: topic.total })}</p>
          {topic.gaps.map(gap => <div key={gap} className="lp-note">· {gap}</div>)}
        </div>
      ))}
      {labels.map((item, index) => <p key={index} className="lp-note mt-2">{item}</p>)}
      {!topics.length && !labels.length && <p className="lp-note mt-3">{t(project.use_progress ? 'projects.noRecords' : 'projects.promptOnly')}</p>}
      {!!snapshot.unavailable?.length && <p className="lp-note">{t('projects.partial')}</p>}
    </details>
  )
}

function SubmissionForm({ project, step, run, busy }: Controls & { step: Milestone }) {
  const { t } = useTranslation()
  const { learningPolicy } = useAuthStatus()
  const { available } = useModules()
  const router = useRouter()
  const last = project.attempts?.at(-1)
  const retry = last?.milestone_id === step.id ? last : null
  const [work, setWork] = useState(retry?.work ?? '')
  const [answer, setAnswer] = useState('')
  const canRead = available(READING_HOME) && (!learningPolicy || learningPolicy.allowedSurfaces.includes('reading'))
  return (
    <form className="mt-5" onSubmit={event => {
      event.preventDefault()
      if (!answer || !work.trim() || busy) return
      run(() => projectsApi.submit(project.id, step.id, { revision: project.revision, work, answer }))
    }}>
      <div className="mb-5 flex flex-wrap gap-2">
        <button className="lp-button" type="button" disabled={busy} onClick={() => {
          setPendingPrompt([t('projects.coach'), project.title, step.title, step.task, step.criteria].join('\n'))
          navigateTask('/chat', router.push)
        }}>
          <MessageCircle size={14} />{t('projects.hint')}
        </button>
        {canRead && <Link className="lp-button" href={scopedUrl(READING_HOME)} target="_blank" rel="noopener noreferrer">
          <BookOpen size={14} />{t('Immersive Reading')}
        </Link>}
      </div>
      <label htmlFor="lp-work" className="lp-heading">{t('projects.work')}</label>
      <textarea
        id="lp-work" rows={project.example ? 2 : 5} className="lp-input"
        maxLength={12000} required value={work} disabled={busy}
        onChange={event => setWork(event.target.value)}
      />
      <fieldset className="mt-5" disabled={busy}>
        <legend className="font-medium">{step.question}</legend>
        <div className="mt-2 grid gap-2">
          {step.choices.map(choice => (
            <label key={choice} className="lp-option">
              <input type="radio" name="choice" checked={answer === choice} required
                value={choice} onChange={() => setAnswer(choice)} />
              <span>{choice}</span>
            </label>
          ))}
        </div>
      </fieldset>
      {retry && <div className="lp-feedback" role="status">
        <strong>{t('projects.revise')}</strong>
        <p>{retry.feedback}</p>
      </div>}
      <div className="lp-actions mt-4">
        <p className="lp-note max-w-sm flex-1">{t(project.example ? 'projects.outputOnly' : 'projects.reviewNote')}</p>
        <button disabled={busy || !work.trim() || !answer} type="submit" className="lp-button lp-primary">
          {busy && <Loader2 size={15} className="motion-safe:animate-spin" />}
          {t(busy ? 'projects.checking' : 'projects.submit')}
        </button>
      </div>
    </form>
  )
}
