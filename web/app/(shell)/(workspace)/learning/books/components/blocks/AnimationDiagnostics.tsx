'use client'

import { FAILURE_CAUSES } from '@/lib/book-failure'
import Link from 'next/link'
import { useState } from 'react'
import { AlertTriangle, ChevronDown, Copy, Loader2, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { repairDetails, type AnimationProgress, type repairFailure } from '@/lib/book-animation'

type Props = {
  progress?: AnimationProgress
  failure?: ReturnType<typeof repairFailure>
  onRetry?: () => void
}

export default function AnimationDiagnostics({ progress, failure, onRetry }: Props) {
  const { t, i18n } = useTranslation()
  const [copy, setCopy] = useState<'idle' | 'done' | 'error'>('idle')
  if (!progress && !failure) return null
  const live = !!progress
  const timeout = !live && failure?.timeout
  const data = repairDetails(progress ?? failure?.data ?? {})
  const heading =
    progress?.state === 'repairing'
      ? t('Repairing animation code…')
      : progress?.state === 'rendering'
        ? t('Rendering animation…')
        : live
          ? t('Generating {{type}}…', { type: t('animation') })
          : timeout
            ? t('Animation code repair exceeded the local time limit.')
            : t('Animation code repair failed.')
  function describeTrigger(trigger: string) {
    const number = trigger.match(/-?\d+/)?.[0]
    if (trigger.startsWith('Layout'))
      return t('Layout check failed') + (number ? ` (${number})` : '')
    if (trigger.startsWith('Manim exited'))
      return t('Manim exited with code {{code}}', { code: number })
    if (trigger.startsWith('Manim')) return t('Manim rendering failed')
    return trigger.includes('timed out') ? t('Visual review timed out') : t('Visual review failed')
  }
  const time = (seconds?: number) =>
    seconds ? new Date(seconds * 1000).toLocaleString(i18n?.resolvedLanguage) : undefined
  const rows = [
    [t('Model'), data.model],
    [t('Repair attempt'), data.attempt],
    [t('Model request'), data.request],
    [t('Time limit (s)'), data.timeout_seconds],
    [t('Reasoning characters'), data.reasoning_chars],
    [t('Output characters'), data.output_chars],
    [t('Last activity'), time(data.last_activity)],
    [t('Failed at'), time(data.failed_at)],
    [t('Finish reason'), data.finish_reason],
  ].filter(([, value]) => value !== undefined)
  async function copyDetails() {
    try {
      await navigator.clipboard.writeText(
        JSON.stringify({ ...data, cause: timeout ? 'local_deadline' : failure?.cause }, null, 2)
      )
      setCopy('done')
    } catch {
      setCopy('error')
    }
  }

  return (
    <section
      className={`rounded-xl border px-4 py-3 text-sm ${live ? 'border-[var(--border)] bg-[var(--background)]' : 'border-amber-500/30 bg-amber-500/5'}`}
    >
      <div className="flex items-start gap-2 font-medium" role="status">
        {live ? (
          <Loader2 aria-hidden className="mt-0.5 size-4 shrink-0 motion-safe:animate-spin" />
        ) : (
          <AlertTriangle
            aria-hidden
            className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400"
          />
        )}
        {heading}
      </div>
      {data.trigger && (
        <p className="mt-1 pl-6 text-xs leading-5 text-[var(--muted-foreground)]">
          {t('Repair trigger')} · {describeTrigger(data.trigger)}
        </p>
      )}
      {!live && !timeout && failure?.cause && (
        <p className="mt-1 pl-6 text-xs">{t(FAILURE_CAUSES[failure.cause])}</p>
      )}
      {!live && (
        <div className="mt-2 flex flex-wrap pl-6 items-center gap-x-4 gap-y-1 text-xs">
          {onRetry && failure?.retryable && (
            <button
              type="button"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 text-xs font-medium hover:bg-[var(--accent)]"
              onClick={onRetry}
            >
              <RotateCcw aria-hidden className="size-3.5" />
              {t('Retry')}
            </button>
          )}
          {timeout && (
            <Link
              className="underline underline-offset-4"
              href="/settings/capabilities?focus=repair-timeout"
            >
              {t('Adjust repair timeout')}
            </Link>
          )}
        </div>
      )}
      {rows.length > 0 && (
        <details
          className="group/repair mt-3 border-t border-[var(--border)] pt-2 text-xs"
          open={live || undefined}
        >
          <summary className="inline-flex cursor-pointer list-none items-center gap-1 py-1 text-[var(--muted-foreground)] hover:text-[var(--foreground)]">
            <ChevronDown aria-hidden className="size-3.5 -rotate-90 group-open/repair:rotate-0" />
            {t('Diagnostics')}
          </summary>
          <dl className="my-2 grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
            {rows.map(([label, value]) => (
              <div key={label} className="flex min-w-0 justify-between gap-2 sm:block">
                <dt className="shrink-0 max-w-1/2 text-[var(--muted-foreground)] sm:max-w-none">
                  {label}
                </dt>
                <dd className="text-right font-medium tabular-nums sm:mt-0.5 sm:text-left [overflow-wrap:anywhere]">
                  {value}
                </dd>
              </div>
            ))}
          </dl>
          {!live && (
            <button
              type="button"
              className="dt-quiet-button h-8 gap-1.5 text-xs"
              onClick={copyDetails}
            >
              <Copy aria-hidden className="size-3.5" />
              <span aria-live="polite">
                {copy === 'done'
                  ? t('Copied')
                  : copy === 'error'
                    ? t('Copy failed')
                    : t('Copy diagnostics')}
              </span>
            </button>
          )}
        </details>
      )}
    </section>
  )
}
