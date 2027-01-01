'use client'

import Link from 'next/link'
import { ArrowRight, CalendarCheck2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { learningSurface } from '@/components/learning/surfaces'
import type { LearningActivity } from '@/lib/learning-dashboard'
import { practiceRoute } from '@/lib/learning-routes'
import type { PracticeSummary } from '@/lib/practice-api'
import { FocusMeter } from './FocusList'

/** What was left open, and what is due: each one click from where it stopped. */
export function FocusResumeCards({
  resume,
  practice,
  compact = false,
}: {
  resume?: LearningActivity
  practice: PracticeSummary | null
  /** One line each, under the chat's composer; nothing due then shows nothing. */
  compact?: boolean
}) {
  const { t, i18n } = useTranslation()
  const due = practice?.due ?? 0
  const review = practice && practice.total > 0 && (due > 0 || !compact)
  if (!resume && !review) return null
  const surface = resume && learningSurface(resume.kind)
  return (
    <div className="dt-focus-resume" data-compact={compact || undefined}>
      {resume && surface && (
        <Link href={resume.href} prefetch={false} className="dt-focus-card is-lead">
          <span className="dt-focus-card-icon">
            <surface.icon size={compact ? 17 : 20} strokeWidth={1.6} aria-hidden />
          </span>
          <span className="min-w-0 flex-1">
            <span className="dt-focus-card-kicker">
              {t('layout.pickUp')}
              {!compact && ` · ${t(surface.title)}`}
            </span>
            <span className="dt-focus-card-title">{resume.title}</span>
            {!compact && resume.progress !== undefined && (
              <span className="dt-focus-card-progress">
                <FocusMeter value={resume.progress} />
                {t('layout.progress', { percent: Math.round(resume.progress * 100) })}
              </span>
            )}
          </span>
          {compact && <span className="dt-focus-card-kind">{t(surface.title)}</span>}
          <ArrowRight size={16} strokeWidth={1.8} aria-hidden className="dt-focus-card-go" />
        </Link>
      )}
      {review && (
        <Link
          href={practiceRoute(due > 0 ? new URLSearchParams({ start: '1' }) : undefined)}
          prefetch={false}
          className="dt-focus-card"
        >
          <span className="dt-focus-card-icon">
            <CalendarCheck2 size={compact ? 17 : 20} strokeWidth={1.6} aria-hidden />
          </span>
          <span className="min-w-0 flex-1">
            <span className="dt-focus-card-kicker">{t("Today's review")}</span>
            <span className="dt-focus-card-title">
              {due > 0 ? t('layout.reviewDue', { count: due }) : t('layout.reviewClear')}
            </span>
            {!compact && due === 0 && practice.next_due_at ? (
              <span className="dt-focus-card-progress">
                {t('Next review: {{date}}', {
                  date: new Intl.DateTimeFormat(i18n.language, { month: 'long', day: 'numeric' }).format(
                    new Date(practice.next_due_at * 1000)
                  ),
                })}
              </span>
            ) : null}
          </span>
          <ArrowRight size={16} strokeWidth={1.8} aria-hidden className="dt-focus-card-go" />
        </Link>
      )}
    </div>
  )
}
