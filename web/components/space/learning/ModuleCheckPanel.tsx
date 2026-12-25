'use client'

import { useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import type {
  MapModule,
  ModuleCheck,
  ModuleCheckAction,
  ModuleCheckCriterion,
  ModuleCheckSummary,
} from '@/lib/learning-api'
import { masterySessionRoute } from '@/lib/learning-routes'
import {
  changeModuleCheck,
  createModuleCheck,
  fetchModuleChecks,
} from '@/lib/mastery-module-checks'
import { randomUuid } from '@/lib/random-uuid'

const buttonClass =
  'rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--accent)] disabled:opacity-50'

function ResultRows({ check, onSelect }: { check: ModuleCheck; onSelect?: (id: string) => void }) {
  const { t } = useTranslation()
  const labels: Record<ModuleCheckCriterion['result'], string> = {
    unchecked: t('Not started'),
    invalidated: t('Evidence changed'),
    unverified: t('Source evidence incomplete'),
    partial_coverage: t('Source evidence incomplete'),
    independent_correct: t('Independent correct'),
    assisted_correct: t('Assisted'),
    qualitative_correct: t('Qualitative review passed'),
    partial: t('Partially correct'),
    incorrect: t('Incorrect'),
  }
  const visualLabels: Record<string, string> = {
    identification: t('Identify elements'),
    relationship: t('Explain relationships'),
    table_graph: t('Read a table or graph'),
    comparison: t('Comparison'),
  }
  return (
    <ul className="space-y-2 text-xs">
      {check.criteria.map(criterion => (
        <li
          key={criterion.criterion_id}
          className="flex flex-wrap items-start justify-between gap-2"
        >
          <div className="min-w-0 flex-1">
            {onSelect ? (
              <button
                type="button"
                className="text-left font-medium hover:underline"
                onClick={() => onSelect(criterion.knowledge_point_id)}
              >
                {criterion.name}
              </button>
            ) : (
              <p className="font-medium">{criterion.name}</p>
            )}
            {criterion.visual_task && (
              <p className="text-[var(--muted-foreground)]">
                {visualLabels[criterion.visual_task] ?? t('Independent visual evidence')}
              </p>
            )}
            {criterion.feedback && (
              <p className="mt-0.5 text-[var(--muted-foreground)]">{criterion.feedback}</p>
            )}
          </div>
          <span className="text-[var(--muted-foreground)]">{labels[criterion.result]}</span>
        </li>
      ))}
    </ul>
  )
}

function CheckSummary({ check }: { check: ModuleCheckSummary }) {
  const { t } = useTranslation()
  const status = {
    in_progress: t('In progress'),
    paused: t('Paused'),
    finished: t('Completed'),
    cancelled: t('Cancelled'),
    stale: t('Evidence changed'),
  }[check.status]
  return (
    <p className="text-xs text-[var(--muted-foreground)]">
      {status} · {!check.full_scope && <>{t('Selected knowledge points')} · </>}
      {t('{{checked}}/{{total}} checks completed', { checked: check.checked, total: check.total })}
      {' · '}
      {t('Independent correct')}: {check.independent_correct}
      {' · '}
      {t('Qualitative review passed')}: {check.qualitative_correct}
    </p>
  )
}

export function ModuleCheckControls({
  pathId,
  module,
  latest,
  onSelect,
}: {
  pathId: string
  module: MapModule
  latest?: ModuleCheckSummary
  onSelect: (id: string) => void
}) {
  const { t } = useTranslation()
  const router = useRouter()
  const [open, setOpen] = useState(false)
  const [selected, setSelected] = useState<string[]>(module.knowledge_points.map(point => point.id))
  const [checks, setChecks] = useState<ModuleCheck[]>([])
  const [total, setTotal] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const requestId = useRef('')
  const eligible = module.total > 0 && module.mastered === module.total
  const load = async (offset = 0) => {
    setBusy(true)
    setError('')
    try {
      const result = await fetchModuleChecks(pathId, { module_id: module.id, offset })
      setChecks(previous => (offset ? [...previous, ...result.checks] : result.checks))
      setTotal(result.total)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t('Update failed'))
    } finally {
      setBusy(false)
    }
  }
  const start = async () => {
    if (!requestId.current) requestId.current = randomUuid()
    setBusy(true)
    setError('')
    try {
      const check = await createModuleCheck(pathId, module.id, requestId.current, selected)
      requestId.current = ''
      router.push(masterySessionRoute(pathId, check.session_id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t('Update failed'))
    } finally {
      setBusy(false)
    }
  }
  const resume = async (check: ModuleCheckSummary) => {
    setBusy(true)
    setError('')
    try {
      const current = await changeModuleCheck(pathId, check.run_id, 'resume')
      router.push(masterySessionRoute(pathId, current.session_id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t('Update failed'))
    } finally {
      setBusy(false)
    }
  }
  if (!eligible && !latest) return null
  return (
    <div className="mx-2.5 mb-2 space-y-2 border-t border-[var(--border)] pt-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={buttonClass}
          aria-expanded={open}
          disabled={busy}
          onClick={() => {
            setOpen(!open)
            if (!open) {
              setSelected(module.knowledge_points.map(point => point.id))
              void load()
            }
          }}
        >
          {t('Module application check')}
        </button>
        {latest && <CheckSummary check={latest} />}
      </div>
      {open && (
        <div className="space-y-3 rounded-lg border border-[var(--border)] p-3">
          {eligible && !checks.some(check => check.status === 'in_progress') && (
            <div className="space-y-2">
              <p className="text-xs font-medium">{t('Select the knowledge points to check.')}</p>
              {module.knowledge_points.map(point => (
                <label key={point.id} className="flex items-center gap-2 text-xs">
                  <input
                    type="checkbox"
                    checked={selected.includes(point.id)}
                    onChange={event => {
                      requestId.current = ''
                      setSelected(current =>
                        event.target.checked
                          ? [...current, point.id]
                          : current.filter(id => id !== point.id)
                      )
                    }}
                  />
                  {point.name}
                </label>
              ))}
              <button
                type="button"
                className={buttonClass}
                disabled={busy || selected.length === 0}
                onClick={() => void start()}
              >
                {t('Start')}
              </button>
            </div>
          )}
          {checks.map(check => (
            <details
              key={check.run_id}
              open={checks[0]?.run_id === check.run_id}
              className="space-y-2"
            >
              <summary className="cursor-pointer">
                <CheckSummary check={check} />
              </summary>
              <ResultRows check={check} onSelect={onSelect} />
              {(check.status === 'in_progress' || check.status === 'paused') && (
                <button
                  type="button"
                  className={buttonClass}
                  disabled={busy}
                  onClick={() => void resume(check)}
                >
                  {t('Continue')}
                </button>
              )}
              {check.status !== 'in_progress' && check.status !== 'paused' && (
                <button
                  type="button"
                  className={buttonClass}
                  onClick={() => router.push(masterySessionRoute(pathId, check.session_id))}
                >
                  {t('Open conversation')}
                </button>
              )}
            </details>
          ))}
          {checks.length < total && (
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              onClick={() => void load(checks.length)}
            >
              {t('Load more')}
            </button>
          )}
          {error && (
            <p role="alert" className="text-xs text-red-600">
              {error}
            </p>
          )}
        </div>
      )}
    </div>
  )
}

const isOpen = (check: ModuleCheckSummary | null) =>
  check?.status === 'in_progress' || check?.status === 'paused'

export function ModuleCheckSession({
  pathId,
  sessionId,
  revision,
  disabled,
  onContinue,
  onOpenChange,
}: {
  pathId: string
  sessionId?: string
  revision: number
  disabled: boolean
  onContinue: (prompt: string) => void
  /** Whether the check still reserves this conversation; an ended one does not. */
  onOpenChange?: (sessionId: string, open: boolean) => void
}) {
  const { t } = useTranslation()
  const [check, setCheck] = useState<ModuleCheck | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!sessionId) return
    let active = true
    void fetchModuleChecks(pathId, { session_id: sessionId })
      .then(result => {
        if (!active) return
        const current = result.checks[0] ?? null
        setCheck(current)
        onOpenChange?.(sessionId, isOpen(current))
      })
      .catch(reason => {
        if (active) setError(reason instanceof Error ? reason.message : t('Update failed'))
      })
    return () => {
      active = false
    }
  }, [pathId, sessionId, revision, onOpenChange, t])
  if (!check || check.session_id !== sessionId) {
    return error ? (
      <p role="alert" className="mx-4 text-xs text-red-600">
        {error}
      </p>
    ) : null
  }
  const action = async (operation: ModuleCheckAction) => {
    setBusy(true)
    setError('')
    try {
      const updated = await changeModuleCheck(pathId, check.run_id, operation)
      setCheck(updated)
      onOpenChange?.(updated.session_id, isOpen(updated))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t('Update failed'))
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="mx-3 mb-2 shrink-0 space-y-2 rounded-lg border border-[var(--border)] p-3 sm:mx-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-medium">
          {t('Module application check')} · {check.module_name}
        </h2>
        <CheckSummary check={check} />
      </div>
      <details className="space-y-2">
        <summary className="cursor-pointer text-xs font-medium">{t('View details')}</summary>
        <div className="max-h-44 overflow-y-auto">
          <ResultRows check={check} />
        </div>
      </details>
      <div className="flex flex-wrap gap-2">
        {check.status === 'in_progress' && (
          <>
            <button
              type="button"
              className={buttonClass}
              disabled={
                busy || disabled || (check.checked === check.total && !check.has_pending_question)
              }
              onClick={() => onContinue(t('Continue the module application check.'))}
            >
              {t('Continue')}
            </button>
            <button
              type="button"
              className={buttonClass}
              disabled={busy || disabled || check.has_pending_question}
              onClick={() => void action('pause')}
            >
              {t('Pause')}
            </button>
            <button
              type="button"
              className={buttonClass}
              disabled={busy || disabled || check.has_pending_question}
              onClick={() => void action('finish')}
            >
              {t('Finish check')}
            </button>
          </>
        )}
        {check.status === 'paused' && (
          <button
            type="button"
            className={buttonClass}
            disabled={busy || disabled}
            onClick={() => void action('resume')}
          >
            {t('Continue')}
          </button>
        )}
        {(check.status === 'in_progress' || check.status === 'paused') && (
          <button
            type="button"
            className={buttonClass}
            disabled={busy || disabled || check.has_pending_question}
            onClick={() => void action('cancel')}
          >
            {t('Cancel')}
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="text-xs text-red-600">
          {error}
        </p>
      )}
    </section>
  )
}
