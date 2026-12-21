'use client'

import { useEffect, useState } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import Link from 'next/link'
import { useTranslation } from 'react-i18next'
import { Archive, ArrowLeft, ArrowRight, FlaskConical, Loader2, Workflow } from 'lucide-react'
import { LearningShell, LearningErrorState, LearningSkeleton } from '@/components/learning/LearningShell'
import { projectsApi, ProjectError, type LearningProject, type ProjectSummary } from '@/lib/learning-projects-api'
import { PROJECTS_HOME, projectRoute } from '@/lib/learning-routes'
import { scopedUrl } from '@/lib/workspace-scope'
import { ProjectWorkspace } from './ProjectWorkspace'
import './projects.css'

function errorKey(reason: unknown) {
  if (reason instanceof ProjectError) {
    switch (reason.status) {
      case 403: return 'projects.denied'
      case 404: return 'projects.missing'
      case 409: return 'projects.conflict'
      case 422: return 'projects.invalid'
      case 503: return 'projects.offline'
    }
  }
  return 'projects.error'
}

export default function LearningProjectsPage({ projectId = '' }: { projectId?: string }) {
  const params = useSearchParams()
  const archived = params.get('archived') === '1'
  return <ProjectView key={projectId || String(archived)} id={projectId} archived={archived} />
}

function ProjectView({ id, archived }: { id: string; archived: boolean }) {
  const { t } = useTranslation()
  const router = useRouter()
  const [items, setItems] = useState<ProjectSummary[]>([])
  const [project, setProject] = useState<LearningProject | null>(null)
  const [loading, setLoading] = useState(true)
  const [reload, setReload] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const request = id
      ? projectsApi.get(id, signal).then(row => { if (!signal.aborted) setProject(row) })
      : projectsApi.list(archived, signal).then(rows => { if (!signal.aborted) setItems(rows) })
    void request.catch(reason => {
      if (!signal.aborted) setError(errorKey(reason))
    }).finally(() => { if (!signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [archived, id, reload])

  async function run(save: () => Promise<LearningProject>) {
    if (busy) return
    setBusy(true)
    setError('')
    const location = window.location.href
    try {
      const next = await save()
      if (window.location.href !== location) return
      if (!id) router.push(projectRoute(next.id))
      else setProject(next)
    } catch (reason) {
      setError(errorKey(reason))
    } finally {
      setBusy(false)
    }
  }

  const indexUrl = scopedUrl(PROJECTS_HOME + (project?.archived ? '?archived=1' : ''))
  return (
    <LearningShell
      icon={Workflow}
      title={project?.title ?? t(archived ? 'projects.archived' : 'projects.title')}
      subtitle={project?.outcome ?? t('projects.description')}
      back={false}
      action={id ? (
        <Link className="lp-button" href={indexUrl}>
          <ArrowLeft size={15} />{t('projects.all')}
        </Link>
      ) : (
        <Link className="lp-button" href={scopedUrl(archived ? PROJECTS_HOME : PROJECTS_HOME + '?archived=1')}>
          {archived ? <ArrowLeft size={15} /> : <Archive size={15} />}
          {t(archived ? 'projects.all' : 'projects.archived')}
        </Link>
      )}
    >
      <div className="lp-page">
        {error && (
          <LearningErrorState
            message={t(error)}
            onRetry={error === 'projects.conflict' || (!project && id) || !items.length && !id && error === 'projects.error'
              ? () => { setError(''); setReload(value => value + 1) }
              : undefined}
          />
        )}
        {id ? (
          project ? <ProjectWorkspace project={project} run={run} busy={busy} /> : loading && <LearningSkeleton />
        ) : (
          <>
            {!archived && <CreateProject run={run} busy={busy} />}
            {loading ? <LearningSkeleton count={2} /> : items.length ? (
              <section className="mt-8">
                <h2 className="lp-heading">{t(archived ? 'projects.archived' : 'projects.resume')}</h2>
                {items.map(item => (
                  <Link key={item.id} className="lp-row" href={projectRoute(item.id)}>
                    <Workflow size={18} className="shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1 truncate font-medium">{item.title}</span>
                    <progress max={item.total} value={item.completed} aria-label={item.title} className="hidden w-28 sm:block" />
                    <span className="tabular-nums text-muted-foreground">{item.completed} / {item.total}</span>
                    <ArrowRight size={15} />
                  </Link>
                ))}
              </section>
            ) : archived && !error && <p className="lp-note">{t('projects.emptyArchive')}</p>}
          </>
        )}
      </div>
    </LearningShell>
  )
}

function CreateProject({ run, busy }: { run: (save: () => Promise<LearningProject>) => void; busy: boolean }) {
  const { t } = useTranslation()
  const [prompt, setPrompt] = useState('')
  const [useProgress, setUseProgress] = useState(true)
  const create = (example: boolean) => run(() => projectsApi.create({
    prompt: example ? t('projects.sample') : prompt.trim(),
    example,
    use_progress: useProgress,
  }))

  return (
    <form onSubmit={event => { event.preventDefault(); create(false) }} className="lp-create">
      <label htmlFor="lp-goal" className="lp-heading">{t('projects.prompt')}</label>
      <textarea
        id="lp-goal" className="lp-input" rows={4} required minLength={2} maxLength={4000}
        placeholder={t('projects.sample')} value={prompt} disabled={busy}
        onChange={event => setPrompt(event.target.value)}
      />
      <div className="lp-actions mt-3">
        <label className="lp-toggle">
          <input type="checkbox" checked={useProgress} disabled={busy} onChange={event => setUseProgress(event.target.checked)} />
          {t('projects.useProgress')}
        </label>
        <button className="lp-button lp-primary" type="submit" disabled={busy || prompt.trim().length < 2}>
          {busy ? <Loader2 className="motion-safe:animate-spin" size={16} /> : <Workflow size={16} />}
          {t(busy ? 'projects.planning' : 'projects.generate')}
        </button>
      </div>
      <p className="lp-note mt-3">{t(useProgress ? 'projects.contextNotice' : 'projects.promptOnly')}</p>
      <div className="lp-example">
        <FlaskConical className="lp-accent shrink-0" size={21} />
        <div className="flex-1">
          <h3 className="font-medium">{t('projects.example')}</h3>
          <p className="lp-note">{t('projects.exampleNote')}</p>
        </div>
        <button className="lp-button" type="button" disabled={busy} onClick={() => create(true)}>
          {t('projects.try')} <ArrowRight size={15} />
        </button>
      </div>
    </form>
  )
}
