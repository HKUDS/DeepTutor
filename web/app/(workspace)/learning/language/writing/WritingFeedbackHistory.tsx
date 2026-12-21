import { useState } from 'react'
import { History } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { WritingGuidance } from './api'

export function WritingFeedbackHistory({ entries, selectedId, label, onSelect, defaultExpanded = false }: {
  entries: WritingGuidance[]
  selectedId?: string
  label: string
  onSelect: (id: string) => void
  defaultExpanded?: boolean
}) {
  const { t, i18n } = useTranslation()
  const [expanded, setExpanded] = useState(defaultExpanded)
  if (entries.length === 0) return null
  const format = new Intl.DateTimeFormat(i18n.resolvedLanguage, { dateStyle: 'medium', timeStyle: 'short' })

  return (
    <details open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}
      className="mt-3 rounded-lg border border-border p-2.5">
      <summary className="cursor-pointer text-xs font-medium">
        <span className="inline-flex items-center gap-1.5">
          <History size={14} aria-hidden />{label} <span className="text-muted-foreground">({entries.length})</span>
        </span>
      </summary>
      <ul className={`mt-2 space-y-1 overflow-y-auto overscroll-contain ${defaultExpanded ? 'max-h-28' : 'max-h-52'}`}>
        {entries.map(entry => (
          <li key={entry.id}>
            <button type="button" aria-pressed={selectedId === entry.id}
              className="flex w-full flex-wrap justify-between gap-x-2 rounded-md px-2 py-1.5 text-start text-xs hover:bg-muted aria-pressed:bg-muted"
              onClick={() => onSelect(entry.id)}>
              <span>{t(entry.mode === 'evaluation' ? 'languageWriting.evaluationTitle' : `languageCoach.${entry.mode}Label`)}</span>
              <time className="text-muted-foreground" dateTime={entry.created_at}>{format.format(new Date(entry.created_at))}</time>
            </button>
          </li>
        ))}
      </ul>
    </details>
  )
}
