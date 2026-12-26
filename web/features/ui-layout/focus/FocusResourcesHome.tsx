'use client'

import { useRouter } from 'next/navigation'
import { useCallback, useEffect, useState } from 'react'
import { BookOpen, Bookmark, PenLine, type LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { PageHeader } from '@/components/layout/FeaturePage'
import { LearningEmptyState, LearningErrorState, LearningSkeleton } from '@/components/learning/LearningShell'
import { listKnowledgeBases } from '@/features/knowledge/api/catalog'
import { readClientCache, withClientCache } from '@/lib/client-cache'
import { listNotebooks } from '@/lib/notebook-api'
import { listNotes } from '@/lib/notes-api'
import { knowledgeBaseRoute } from '@/lib/resource-routes'
import { navigateTask, scopedUrl } from '@/lib/workspace-scope'
import { FocusCreateMenu, FocusList, FocusSearch } from './FocusList'

type Kind = 'knowledge' | 'notes' | 'favorites'

interface Resource {
  kind: Kind
  id: string
  title: string
  href: string
  count?: number
  updatedAt?: number
}

const KINDS: Record<Kind, { title: string; icon: LucideIcon; href: string; create: string }> = {
  knowledge: { title: 'Knowledge base', icon: BookOpen, href: '/knowledge-bases', create: 'New knowledge base' },
  notes: { title: 'Co-Writer', icon: PenLine, href: '/co-writer', create: 'New page' },
  favorites: { title: 'Favorites', icon: Bookmark, href: '/notebooks', create: 'New notebook' },
}
const KIND_ORDER: readonly Kind[] = ['knowledge', 'notes', 'favorites']
const CACHE_KEY = 'focus:resources'
const PAGE = 20

const seconds = (value: unknown): number | undefined => {
  if (typeof value !== 'string' || !value) return undefined
  const time = Date.parse(value)
  return Number.isNaN(time) ? undefined : time / 1000
}

const LOADERS: Record<Kind, () => Promise<Resource[]>> = {
  knowledge: async () =>
    (await listKnowledgeBases({ library: true })).map(base => ({
      kind: 'knowledge',
      id: base.id || base.name,
      title: base.name,
      href: knowledgeBaseRoute(base.id || base.name),
      count: Number(base.statistics?.raw_documents) || undefined,
      updatedAt: seconds(base.metadata?.last_updated) ?? seconds(base.metadata?.created_at),
    })),
  notes: async () =>
    (await listNotes()).documents.map(note => ({
      kind: 'notes',
      id: note.id,
      title: note.title,
      href: `/co-writer/${encodeURIComponent(note.id)}`,
      updatedAt: note.updated_at,
    })),
  favorites: async () =>
    (await listNotebooks()).map(notebook => ({
      kind: 'favorites',
      id: notebook.id,
      title: notebook.name,
      href: `/notebooks/${encodeURIComponent(notebook.id)}`,
      count: notebook.record_count,
      updatedAt: notebook.updated_at,
    })),
}

interface Index {
  rows: Resource[]
  failed: Kind[]
}

async function loadIndex(): Promise<Index> {
  // Each source on its own, so one that is down does not empty the page.
  const settled = await Promise.allSettled(KIND_ORDER.map(kind => LOADERS[kind]()))
  return {
    rows: settled
      .flatMap(result => (result.status === 'fulfilled' ? result.value : []))
      .sort((a, b) => (b.updatedAt ?? 0) - (a.updatedAt ?? 0)),
    failed: KIND_ORDER.filter((_, index) => settled[index].status === 'rejected'),
  }
}

/** `/space`: everything the learner keeps, in one searchable list. */
export function FocusResourcesHome() {
  const { t } = useTranslation()
  const router = useRouter()
  const [index, setIndex] = useState<Index | null>(() => readClientCache<Index>(CACHE_KEY) ?? null)
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const [attempt, setAttempt] = useState(0)
  const retry = useCallback(() => setAttempt(value => value + 1), [])
  useEffect(() => {
    let alive = true
    void withClientCache(CACHE_KEY, loadIndex, { force: true }).then(next => {
      if (alive) setIndex(next)
    })
    return () => {
      alive = false
    }
  }, [attempt])

  const titleOf = (row: Resource) => row.title || t('Untitled')
  const needle = query.trim().toLocaleLowerCase()
  const rows = (index?.rows ?? []).filter(row =>
    `${titleOf(row)} ${t(KINDS[row.kind].title)}`.toLocaleLowerCase().includes(needle)
  )
  const choices = KIND_ORDER.map(kind => ({
    key: kind,
    label: t(KINDS[kind].create),
    icon: KINDS[kind].icon,
    onSelect: () => navigateTask(`${KINDS[kind].href}?create=1`, router.push),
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
      {index && index.failed.length > 0 && (
        <LearningErrorState
          message={t('Some learning activity could not be loaded: {{sources}}.', {
            sources: index.failed.map(kind => t(KINDS[kind].title)).join(t('source list separator')),
          })}
          onRetry={retry}
        />
      )}
      {!index ? (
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
                icon: KINDS[row.kind].icon,
                detail: [t(KINDS[row.kind].title), countOf(row)].filter(Boolean).join(' · '),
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
