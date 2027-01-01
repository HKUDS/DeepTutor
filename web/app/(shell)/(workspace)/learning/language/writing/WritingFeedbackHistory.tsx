import { useEffect, useRef } from 'react'
import { History } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { formatRelativeTime } from '@/lib/relative-time'
import type { WritingGuidance } from './api'
import { excerptPreview } from './writing-ranges'

function guidancePreview(entry: WritingGuidance) {
  const source = entry.selection.trim() || entry.patterns?.[0]?.template
  if (source) return excerptPreview(source, 120)
  return excerptPreview(entry.message.replace(/^\s*(?:#{1,6}|[-*+] |\d+[.)])\s*/gm, '').replace(/\*\*|`/g, ''), 120)
}

function compactHistoryTime(value: string, locale: string) {
  const date = new Date(value)
  const now = new Date()
  const age = Math.abs(now.getTime() - date.getTime())
  if (age < 7 * 24 * 60 * 60 * 1000) {
    // Recent actions need minute-level detail at most.
    return formatRelativeTime((age < 60_000 ? now.getTime() : date.getTime()) / 1000, locale)
  }
  return new Intl.DateTimeFormat(locale, {
    month: 'short', day: 'numeric', ...(date.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}),
  }).format(date)
}

export function WritingFeedbackHistory({ entries, selectedId, label, onSelect }: {
  entries: WritingGuidance[]
  selectedId?: string
  label: string
  onSelect: (id: string) => void
}) {
  const { t, i18n } = useTranslation()
  const listRef = useRef<HTMLUListElement>(null)
  useEffect(() => {
    const list = listRef.current
    const selected = list?.querySelector<HTMLElement>('[aria-pressed="true"]')
    if (!list || !selected || list.scrollHeight <= list.clientHeight) return
    const viewport = list.getBoundingClientRect()
    const row = selected.getBoundingClientRect()
    if (row.top < viewport.top) list.scrollTop += row.top - viewport.top
    else if (row.bottom > viewport.bottom) list.scrollTop += row.bottom - viewport.bottom
  }, [selectedId, entries.length])
  if (entries.length === 0) return null
  const locale = i18n.resolvedLanguage ?? i18n.language
  const format = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' })

  return (
    <section aria-label={label} className="mt-3 rounded-lg border border-border p-2.5 lg:flex lg:min-h-0 lg:flex-col">
      <h4 className="flex shrink-0 items-center gap-1.5 text-xs font-medium">
        <History size={14} aria-hidden />{label} <span className="text-muted-foreground">({entries.length})</span>
      </h4>
      <ul ref={listRef} className="mt-2 space-y-1 lg:min-h-0 lg:overflow-y-auto lg:overscroll-contain lg:[scrollbar-color:var(--muted-foreground)_transparent]">
        {entries.map(entry => (
          <li key={entry.id}>
            <button type="button" aria-pressed={selectedId === entry.id}
              className="grid w-full min-w-0 grid-cols-1 gap-0.5 rounded-md px-2 py-1.5 text-start text-xs hover:bg-muted aria-pressed:bg-muted"
              onClick={() => onSelect(entry.id)}>
              <span className="flex flex-wrap items-baseline justify-between gap-x-2">
                <span className="font-medium">{t(entry.mode === 'evaluation' ? 'languageWriting.evaluationTitle' : `languageCoach.${entry.mode}Label`)}</span>
                <time className="shrink-0 text-muted-foreground" dateTime={entry.created_at}
                  title={format.format(new Date(entry.created_at))}>{compactHistoryTime(entry.created_at, locale)}</time>
              </span>
              <span dir="auto" className="min-w-0 truncate text-muted-foreground">{guidancePreview(entry)}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
