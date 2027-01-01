'use client'

import { Pin } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { setMasteryTopicPinned, type MasteryTopic } from '@/lib/learning-api'
import Tooltip from '@/shared/ui/Tooltip'
import { topicDisplayName } from './format'

export function TopicPin({
  topic,
  onPinned,
  onError,
}: {
  topic: MasteryTopic
  onPinned: (topic: MasteryTopic, pinned: boolean) => void
  onError: (message: string) => void
}) {
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  const pinned = !!topic.metadata.pinned
  const name = topicDisplayName(topic, t)
  const label = pinned ? t('Unpin {{name}}', { name }) : t('Pin {{name}}', { name })
  const toggle = async () => {
    setBusy(true)
    onError('')
    try {
      const result = await setMasteryTopicPinned(topic.path_id, !pinned, topic.content_workspace_id)
      onPinned(topic, result.pinned)
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : t('Could not save.'))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Tooltip label={label} className="absolute right-2 top-3">
      <button
        type="button"
        disabled={busy}
        aria-label={label}
        onClick={() => void toggle()}
        className={`flex h-7 w-7 items-center justify-center rounded-lg hover:bg-[var(--accent)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:opacity-50 ${
          pinned ? 'text-[var(--primary)]' : 'text-[var(--muted-foreground)]'
        }`}
      >
        <Pin size={15} fill={pinned ? 'currentColor' : 'none'} />
      </button>
    </Tooltip>
  )
}
