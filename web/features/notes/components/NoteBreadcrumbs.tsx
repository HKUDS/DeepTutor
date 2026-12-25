'use client'

import type { MouseEvent } from 'react'
import Link from 'next/link'
import { useTranslation } from 'react-i18next'
import { Pin } from 'lucide-react'
import { FeatureCrumb, InstanceCrumb } from '@/components/layout/LocationCrumbs'
import type { useShelfFeature } from '@/components/sidebar/PageBar'
import type { NotePage, NoteSummary } from '@/lib/notes-api'

function Crumb({
  page,
  onNavigate,
}: {
  page: Pick<NoteSummary, 'id' | 'title' | 'icon'>
  onNavigate: (event: MouseEvent<HTMLAnchorElement>, id: string) => void
}) {
  const { t } = useTranslation()
  return (
    <Link
      href={`/co-writer/${page.id}`}
      className="dt-note-crumb"
      onClick={event => onNavigate(event, page.id)}
    >
      {page.icon && <span aria-hidden>{page.icon}</span>}
      <span className="truncate">{page.title || t('Untitled')}</span>
    </Link>
  )
}

export default function NoteBreadcrumbs({
  page,
  pages,
  feature,
  embedded,
  onNavigate,
  onOpenPage,
  onCreatePage,
}: {
  page: NotePage | null
  pages: NoteSummary[]
  feature: ReturnType<typeof useShelfFeature>
  embedded: boolean
  onNavigate: (event: MouseEvent<HTMLAnchorElement>, id: string) => void
  onOpenPage: (id: string) => void
  onCreatePage: () => void
}) {
  const { t } = useTranslation()
  const byId = new Map(pages.map(p => [p.id, p]))
  const ancestors: NoteSummary[] = []
  for (
    let parent = page?.parent_id ? byId.get(page.parent_id) : undefined, guard = 0;
    parent && guard < 12;
    parent = parent.parent_id ? byId.get(parent.parent_id) : undefined, guard++
  )
    ancestors.unshift(parent)
  // Deep pages keep their first and last ancestor; the middle folds away.
  const shown = ancestors.length > 2 ? [ancestors[0], null, ancestors.at(-1)!] : ancestors
  return (
    <nav className="dt-note-breadcrumb" aria-label={t('Breadcrumb')}>
      {!embedded && feature && (
        <span className="dt-note-feature">
          <FeatureCrumb section={feature.section} page={feature.page} />
        </span>
      )}
      {shown.map((ancestor, i) => (
        <span key={ancestor?.id ?? `gap-${i}`} className="contents">
          {(i > 0 || (!embedded && feature)) && (
            <span aria-hidden className="dt-crumb-sep">
              /
            </span>
          )}
          {ancestor ? (
            <Crumb page={ancestor} onNavigate={onNavigate} />
          ) : (
            <span className="dt-note-crumb is-gap">…</span>
          )}
        </span>
      ))}
      {page && (
        <span className="dt-note-current" aria-current="page">
          <InstanceCrumb
            label={
              <>
                {page.icon && <span aria-hidden>{page.icon} </span>}
                {page.title || t('Untitled')}
              </>
            }
            separator={shown.length > 0 || (!embedded && Boolean(feature))}
            menuLabel={t('Notebook pages')}
            currentId={page.id}
            load={async () =>
              pages.filter(entry => !entry.archived)
                .sort((a, b) => (b.updated_at ?? 0) - (a.updated_at ?? 0))
                .map(entry => ({
                  id: entry.id,
                  label: `${entry.icon ? `${entry.icon} ` : ''}${entry.title || t('Untitled')}`,
                  updatedAt: entry.updated_at,
                }))
            }
            onSelect={item => onOpenPage(item.id)}
            create={{ label: t('New page'), onSelect: onCreatePage }}
            all={embedded ? undefined : { label: t('All pages'), href: '/co-writer' }}
          />
          {page.pinned && <Pin size={11} className="shrink-0 opacity-50" aria-label={t('Pinned page')} />}
        </span>
      )}
    </nav>
  )
}
