'use client'

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Archive, ArchiveRestore, MoreHorizontal, Pause, Play } from 'lucide-react'

import { setMasteryTopicArchived, updateMasteryReviewSettings, type MasteryTopic } from '@/lib/learning-api'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'

export function TopicActions({
  topic,
  name,
  onChanged,
}: {
  topic: MasteryTopic
  name: string
  onChanged: () => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const archived = topic.metadata.status === 'archived'
  const paused = topic.review_settings?.paused ?? false
  const ArchiveIcon = archived ? ArchiveRestore : Archive
  const ReviewIcon = paused ? Play : Pause
  const label = t('Topic actions: {{name}}', { name })
  const item =
    'flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--accent)] focus:bg-[var(--accent)] focus:outline-none disabled:opacity-50'

  const save = async (action: 'archive' | 'reviews') => {
    setSaving(true)
    setError('')
    try {
      if (action === 'archive') await setMasteryTopicArchived(topic.path_id, !archived)
      else await updateMasteryReviewSettings(topic.path_id, { paused: !paused })
      setOpen(false)
      onChanged()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t('Could not save.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        onClick={() => setOpen(value => !value)}
        className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
      >
        <MoreHorizontal size={16} />
      </button>
      {open && (
        <div
          role="menu"
          aria-label={label}
          className="absolute bottom-full right-0 z-20 mb-1 w-56 rounded-xl border border-[var(--border)] bg-[var(--popover)] p-1.5 text-xs shadow-xl"
        >
          <button type="button" role="menuitem" disabled={saving} className={item} onClick={() => void save('archive')}>
            <ArchiveIcon size={14} className="shrink-0" />
            <span>
              {archived ? t('Restore') : t('Archive')}
              {!archived && (
                <span className="block pt-1 text-[11px] text-[var(--muted-foreground)]">
                  {paused ? t('Reviews will stay paused.') : t('Pause reviews')}
                </span>
              )}
            </span>
          </button>
          {!archived && <button type="button" role="menuitem" disabled={saving} className={item} onClick={() => void save('reviews')}>
            <ReviewIcon size={14} className="shrink-0" />
            {paused ? t('Resume reviews') : t('Pause reviews')}
          </button>}
          {error && <p role="alert" className="break-words px-2 py-1 text-red-600">{error}</p>}
        </div>
      )}
    </div>
  )
}
