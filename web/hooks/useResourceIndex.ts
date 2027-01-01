'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { BookOpen, Bookmark, PenLine, type LucideIcon } from 'lucide-react'
import { listKnowledgeBases } from '@/features/knowledge/api/catalog'
import { readClientCache, withClientCache } from '@/lib/client-cache'
import { listNotebooks } from '@/lib/notebook-api'
import { listNotes } from '@/lib/notes-api'
import { knowledgeBaseRoute, notebookRoute } from '@/lib/resource-routes'

export type ResourceKind = 'knowledge' | 'notes' | 'favorites'

export interface Resource {
  kind: ResourceKind
  id: string
  title: string
  href: string
  count?: number
  updatedAt?: number
}

export const RESOURCE_KINDS: Record<ResourceKind, { title: string; icon: LucideIcon; href: string; create: string }> = {
  knowledge: { title: 'Knowledge base', icon: BookOpen, href: '/knowledge-bases', create: 'New knowledge base' },
  notes: { title: 'Co-Writer', icon: PenLine, href: '/co-writer', create: 'New page' },
  favorites: { title: 'Favorites', icon: Bookmark, href: '/notebooks', create: 'New notebook' },
}
export const RESOURCE_KIND_ORDER: readonly ResourceKind[] = ['knowledge', 'notes', 'favorites']
const TIMEOUT_MS = 20_000

const seconds = (value: unknown): number | undefined => {
  if (typeof value !== 'string' || !value) return undefined
  const time = Date.parse(value)
  return Number.isNaN(time) ? undefined : time / 1000
}

// Every request carries the tab's workspace, and the server answers with that
// workspace's rows only — the "library" flag asks for the Knowledge Center's
// own list (and ids its pages open), not for other workspaces.
const LOADERS: Record<ResourceKind, () => Promise<Resource[]>> = {
  knowledge: async () =>
    (await listKnowledgeBases({ library: true, force: true })).map(base => ({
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
      href: notebookRoute(notebook.id),
      count: notebook.record_count,
      updatedAt: notebook.updated_at,
    })),
}

const cacheKey = (kind: ResourceKind) => `resources:${kind}`

/** A source that never answers counts as failed instead of loading forever. */
function withTimeout<T>(promise: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout>
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error('Resource list timed out')), TIMEOUT_MS)
  })
  return Promise.race([promise, timeout]).finally(() => clearTimeout(timer))
}

type Loaded = Partial<Record<ResourceKind, Resource[]>>

/**
 * What the current workspace keeps: knowledge bases, notes and favorites, by
 * name. Shared by `/space` and the sidebar's search so both find the same rows.
 * Each source loads on its own: one that is slow or down holds up no other.
 */
export function useResourceIndex(enabled = true) {
  const [loaded, setLoaded] = useState<Loaded>(() =>
    Object.fromEntries(RESOURCE_KIND_ORDER.map(kind => [kind, readClientCache<Resource[]>(cacheKey(kind))]))
  )
  const [failed, setFailed] = useState<readonly ResourceKind[]>([])
  const [pending, setPending] = useState<readonly ResourceKind[]>(RESOURCE_KIND_ORDER)
  const [attempt, setAttempt] = useState(0)
  const retry = useCallback(() => {
    setPending(RESOURCE_KIND_ORDER)
    setAttempt(value => value + 1)
  }, [])
  useEffect(() => {
    if (!enabled) return
    let alive = true
    for (const kind of RESOURCE_KIND_ORDER) {
      void withTimeout(withClientCache(cacheKey(kind), LOADERS[kind], { force: true }))
        .then(
          rows => {
            if (!alive) return
            setLoaded(previous => ({ ...previous, [kind]: rows }))
            setFailed(previous => previous.filter(item => item !== kind))
          },
          () => {
            if (alive) setFailed(previous => [...previous.filter(item => item !== kind), kind])
          }
        )
        .finally(() => {
          if (alive) setPending(previous => previous.filter(item => item !== kind))
        })
    }
    return () => {
      alive = false
    }
  }, [enabled, attempt])
  const rows = useMemo(
    () =>
      RESOURCE_KIND_ORDER.flatMap(kind => loaded[kind] ?? []).sort((a, b) => (b.updatedAt ?? 0) - (a.updatedAt ?? 0)),
    [loaded]
  )
  return {
    rows,
    /** Kinds whose last request failed; rows already read stay in `rows`. */
    failed,
    /** Kinds not answered yet since mounting (or since `retry`), cached or not. */
    pending,
    /** Every kind has rows or has failed, so an empty list really is empty. */
    ready: RESOURCE_KIND_ORDER.every(kind => loaded[kind] !== undefined || !pending.includes(kind)),
    retry,
  }
}
