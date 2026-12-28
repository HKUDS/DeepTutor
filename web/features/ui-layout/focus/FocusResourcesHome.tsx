'use client'

import { useRouter } from 'next/navigation'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { PageHeader } from '@/components/layout/FeaturePage'
import { LearningEmptyState, LearningErrorState, LearningSkeleton } from '@/components/learning/LearningShell'
import {
  RESOURCE_KINDS,
  RESOURCE_KIND_ORDER,
  useResourceIndex,
  type Resource,
} from '@/hooks/useResourceIndex'
import { navigateTask, scopedUrl } from '@/lib/workspace-scope'
import { FocusCreateMenu, FocusList, FocusSearch } from './FocusList'

const PAGE = 20

/** `/space`: everything the learner keeps, in one searchable list. */
export function FocusResourcesHome() {
  const { t } = useTranslation()
  const router = useRouter()
  const index = useResourceIndex()
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)

  const titleOf = (row: Resource) => row.title || t('Untitled')
  const needle = query.trim().toLocaleLowerCase()
  const rows = index.rows.filter(row =>
    `${titleOf(row)} ${t(RESOURCE_KINDS[row.kind].title)}`.toLocaleLowerCase().includes(needle)
  )
  const choices = RESOURCE_KIND_ORDER.map(kind => ({
    key: kind,
    label: t(RESOURCE_KINDS[kind].create),
    icon: RESOURCE_KINDS[kind].icon,
    onSelect: () => navigateTask(`${RESOURCE_KINDS[kind].href}?create=1`, router.push),
  }))
  const countOf = (row: Resource) =>
    row.count === undefined
      ? ''
      : row.kind === 'knowledge'
        ? t('{{count}} documents', { count: row.count })
        : t('layout.itemCount', { count: row.count })
  return (
    <div>
      <PageHeader
        title={t('navigation.resources')}
        description={t('layout.resourcesDescription')}
        action={<FocusCreateMenu label={t('New')} choices={choices} />}
      />
      {index.failed.length > 0 && (
        <LearningErrorState
          message={t('Some learning activity could not be loaded: {{sources}}.', {
            sources: index.failed.map(kind => t(RESOURCE_KINDS[kind].title)).join(t('source list separator')),
          })}
          onRetry={index.retry}
        />
      )}
      {!index.ready ? (
        <LearningSkeleton count={4} />
      ) : index.rows.length ? (
        <>
          <div className="dt-focus-list-head is-search">
            <FocusSearch
              value={query}
              label={t('layout.searchResources')}
              onChange={value => {
                setQuery(value)
                setLimit(PAGE)
              }}
            />
          </div>
          {rows.length ? (
            <FocusList
              items={rows.slice(0, limit).map(row => ({
                key: `${row.kind}:${row.id}`,
                href: scopedUrl(row.href),
                title: titleOf(row),
                icon: RESOURCE_KINDS[row.kind].icon,
                detail: [t(RESOURCE_KINDS[row.kind].title), countOf(row)].filter(Boolean).join(' · '),
                updatedAt: row.updatedAt,
              }))}
            />
          ) : (
            <p className="dt-focus-none">{t('navigation.noResults')}</p>
          )}
          {rows.length > limit && (
            <button type="button" className="dt-focus-more" onClick={() => setLimit(value => value + PAGE)}>
              {t('Show more')}
            </button>
          )}
        </>
      ) : (
        !index.failed.length && (
          <LearningEmptyState
            title={t('layout.noResources')}
            description={t('layout.noResourcesHint')}
            action={
              <div className="dt-focus-starts">
                {choices.map(choice => (
                  <button key={choice.key} type="button" onClick={choice.onSelect}>
                    <choice.icon size={18} strokeWidth={1.6} aria-hidden />
                    <span>{choice.label}</span>
                  </button>
                ))}
              </div>
            }
          />
        )
      )}
    </div>
  )
}
