'use client'

import { masteryTopicRoute } from '@/lib/learning-routes'

import Link from 'next/link'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { CircleCheck, FolderInput, Route } from 'lucide-react'

import type { MasteryTopic } from '@/lib/learning-api'

import { topicDisplayName } from './format'
import { LearningCardContent } from '@/components/learning/LearningCard'
import Tooltip from '@/shared/ui/Tooltip'

export function TopicMapCard({
  pin,
  topic,
  onMove,
}: {
  pin?: ReactNode
  topic: MasteryTopic
  /** Offers "Move to…" on the card; the path's folder is the only thing it changes. */
  onMove?: (trigger: HTMLButtonElement) => void
}) {
  const { t } = useTranslation()
  const { map, metadata } = topic
  const total = map.counts.total
  const mastered = map.counts.mastered
  const progress = total ? mastered / total : 0
  const displayName = topicDisplayName(topic, t)

  const card = (
    <Link
      href={masteryTopicRoute(topic.path_id, topic.content_workspace_id)}
      aria-label={t('Open {{name}}, {{mastered}} of {{total}} knowledge points complete', {
        name: displayName,
        mastered,
        total,
      })}
      className="mastery-map-card group block overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
    >
      <div className={`flex items-center gap-3 p-4 ${pin ? 'pr-11' : ''}`}>
        <LearningCardContent
          title={displayName}
          subtitle={metadata.description || metadata.goal}
          icon={map.complete ? <CircleCheck size={19} /> : <Route size={19} />}
          updatedAt={topic.updated_at}
          progress={progress}
        />
      </div>
      <div
        className={`flex flex-wrap gap-x-3 gap-y-1 border-t border-[var(--border)] py-3 pl-4 text-[11px] text-[var(--muted-foreground)] ${
          onMove ? 'pr-11' : 'pr-4'
        }`}
      >
        <span>{t('{{count}} modules', { count: map.modules.length })}</span>
        <span>
          {mastered}/{total} {t('knowledge points')}
        </span>
        <span>{t('{{count}} sessions', { count: topic.session_count })}</span>
      </div>
    </Link>
  )
  // Keep controls beside the link so they remain independently focusable.
  return (
    <div className="relative">
      {card}
      {pin}
      {onMove && (
        <Tooltip label={t('Move to…')} className="absolute bottom-1.5 right-2">
          <button
            type="button"
            onClick={event => onMove(event.currentTarget)}
            aria-label={t('Move {{name}} to a folder', { name: displayName })}
            className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] hover:text-[var(--foreground)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            <FolderInput size={14} />
          </button>
        </Tooltip>
      )}
    </div>
  )
}
