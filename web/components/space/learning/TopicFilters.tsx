'use client'

import { Search } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { MasteryTopic } from '@/lib/learning-api'
import { topicDisplayName, type Translate } from './format'

export interface TopicFilters {
  query: string
  status: 'all' | 'new' | 'learning' | 'complete'
  order: 'updated' | 'created' | 'name' | 'progress'
}

function statusOf({ map }: MasteryTopic) {
  if (map.complete) return 'complete'
  return map.counts.learning || map.counts.mastered ? 'learning' : 'new'
}

function progressOf({ map }: MasteryTopic) {
  return map.counts.total ? map.counts.mastered / map.counts.total : 0
}

/** Sort a copy so the review queue always keeps the server's order. */
export function visibleTopics(
  topics: MasteryTopic[],
  { query, status, order }: TopicFilters,
  t: Translate
) {
  const search = query.trim().toLowerCase()
  return topics
    .filter(topic =>
      (status === 'all' || statusOf(topic) === status) &&
      (!search || topicDisplayName(topic, t).toLowerCase().includes(search))
    )
    .sort((a, b) => {
      const pinOrder = Number(!!b.metadata.pinned) - Number(!!a.metadata.pinned)
      if (pinOrder) return pinOrder
      switch (order) {
        case 'created':
          return b.metadata.created_at - a.metadata.created_at
        case 'name':
          return topicDisplayName(a, t).localeCompare(topicDisplayName(b, t), undefined, {
            sensitivity: 'base',
          })
        case 'progress':
          return progressOf(b) - progressOf(a)
        case 'updated':
          return b.updated_at - a.updated_at
      }
    })
}

export function TopicFilterBar({
  filters,
  onChange,
}: {
  filters: TopicFilters
  onChange: (filters: TopicFilters) => void
}) {
  const { t } = useTranslation()
  const field =
    'h-9 min-w-0 rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]'
  return (
    <div className="mt-7 flex flex-wrap gap-2">
      <label className="relative min-w-0 flex-[1_1_16rem]">
        <Search size={15} className="absolute left-3 top-2.5 text-[var(--muted-foreground)]" />
        <input
          type="search"
          aria-label={t('Search topics')}
          placeholder={t('Search topics')}
          value={filters.query}
          onChange={event => onChange({ ...filters, query: event.target.value })}
          className={`${field} w-full pl-9`}
        />
      </label>
      <select
        aria-label={t('Status')}
        value={filters.status}
        onChange={event => onChange({ ...filters, status: event.target.value as TopicFilters['status'] })}
        className={field}
      >
        <option value="all">{t('All')}</option>
        <option value="new">{t('Not started')}</option>
        <option value="learning">{t('mastery.status.learning')}</option>
        <option value="complete">{t('Completed')}</option>
      </select>
      <select
        aria-label={t('navigation.sortRecords')}
        value={filters.order}
        onChange={event => onChange({ ...filters, order: event.target.value as TopicFilters['order'] })}
        className={field}
      >
        <option value="updated">{t('Updated')}</option>
        <option value="created">{t('navigation.createdTime')}</option>
        <option value="name">{t('Name')}</option>
        <option value="progress">{t('Progress')}</option>
      </select>
    </div>
  )
}
