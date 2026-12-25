'use client'

import { ArrowRight, Folder, Loader2 } from 'lucide-react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useEffect, useRef, useState, useTransition } from 'react'
import { useTranslation } from 'react-i18next'

import { learningLibrary } from '@/lib/learning-library'
import { MASTERY_HOME, masterySessionsRoute } from '@/lib/learning-routes'
import { collectionOverview, type CollectionSummary, type CollectionTopic } from '@/lib/mastery-collection'
import { masteryOpeningMessage, masteryOpeningScope } from '@/lib/mastery-mode'
import { setPendingPrompt } from '@/lib/pending-prompt'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'

export function CollectionStats({ summary }: { summary: CollectionSummary }) {
  const { t } = useTranslation()
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums text-[var(--muted-foreground)]">
      <span>{t('collectionReview.completed', { completed: summary.completed, total: summary.topics })}</span>
      <span>{t('collectionReview.mastered', { mastered: summary.mastered, total: summary.points })}</span>
      <span className={summary.due ? 'font-medium text-[var(--primary)]' : undefined}>
        {t('collectionReview.due', { due: summary.due })}
      </span>
    </span>
  )
}

/** A click starts one ordinary review conversation. No copied schedule or
 * client-side completion flags: re-read the library before every hand-off. */
export function CollectionReview({
  folderId, name, currentPath, disabled,
}: {
  folderId: string
  name: string
  currentPath?: string
  disabled?: boolean
}) {
  const { t } = useTranslation()
  const router = useRouter()
  const [pending, startTransition] = useTransition()
  const [loading, setLoading] = useState(false)
  const [message, setMessage] = useState('')
  const request = useRef<symbol | null>(null)
  useEffect(() => () => { request.current = null }, [folderId, currentPath])

  async function advance() {
    if (request.current || pending || disabled) return
    const token = Symbol()
    request.current = token
    const workspace = activeWorkspaceId()
    setLoading(true)
    setMessage('')
    try {
      const { items } = await learningLibrary<CollectionTopic>('mastery')
      if (request.current !== token || activeWorkspaceId() !== workspace) return
      const queue = collectionOverview(items, workspace).folders.get(folderId)?.queue ?? []
      const remaining = queue.find(entry => entry.topic.path_id === currentPath)
      if (remaining) {
        setMessage(t('collectionReview.remaining', { due: remaining.reviews.length }))
        return
      }
      const next = queue[0]
      if (!next) {
        setMessage(t('collectionReview.done'))
        return
      }
      const path = next.topic.path_id
      setPendingPrompt(
        masteryOpeningMessage('review', t, {
          dueTitles: next.reviews.slice(0, 5).map(review => review.knowledge_point_name),
        }),
        masteryOpeningScope(path, 'review', workspace)
      )
      const query = new URLSearchParams({ mode: 'review', review_folder: folderId })
      startTransition(() => router.push(masterySessionsRoute(path, query, workspace)))
    } catch {
      if (request.current === token) setMessage(t('collectionReview.failed'))
    } finally {
      if (request.current === token) {
        request.current = null
        setLoading(false)
      }
    }
  }

  return (
    <div className={currentPath
      ? 'flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-[var(--border)] px-4 py-2 text-xs'
      : 'flex flex-wrap items-center gap-2 text-xs'}>
      {currentPath && (
        <Link href={scopedUrl(MASTERY_HOME)} className="inline-flex min-w-0 items-center gap-1.5 hover:underline">
          <Folder size={14} className="shrink-0" /><span className="truncate">{name}</span>
        </Link>
      )}
      {message && <span role="status">{message}</span>}
      <button
        type="button"
        disabled={disabled || loading || pending}
        onClick={advance}
        className="ml-auto inline-flex min-h-8 items-center gap-1 rounded-lg px-2 font-medium text-[var(--primary)] hover:bg-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:opacity-50"
      >
        {currentPath ? t('collectionReview.next') : t('collectionReview.start')}
        {loading || pending ? <Loader2 size={14} className="animate-spin" /> : <ArrowRight size={14} />}
      </button>
    </div>
  )
}
