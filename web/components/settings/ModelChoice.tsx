'use client'

import { useState } from 'react'
import { Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { ModelChoiceRow } from '@/lib/provider-catalog'
import { registryButton } from './RegistryControls'
import { inputClass } from './shared'

export type ModelSelection = {
  ids: string[]
  /** The model to switch to, new or already added; null keeps the default in use. */
  defaultId: string | null
}

const tagClass =
  'shrink-0 rounded-full bg-[color-mix(in_srgb,var(--primary)_12%,transparent)] px-2 text-[11.5px] font-medium leading-[18px] text-[var(--primary)]'

const textButton =
  'underline decoration-[var(--border)] underline-offset-4 transition-colors hover:text-[var(--foreground)] disabled:opacity-50 disabled:hover:text-[var(--muted-foreground)]'

/**
 * Pick models for one service: any number, one of them the default.
 *
 * Without a default in use the first pick becomes it. With one, picking only
 * adds, and switching takes an explicit click, so adding a model to compare
 * never changes what answers the next message.
 */
export function ModelChoice({
  rows,
  existing = [],
  current,
  value,
  onChange,
  hasDefault,
  disabled = false,
}: {
  rows: ModelChoiceRow[]
  /** Already configured with this provider. */
  existing?: string[]
  /** The added model that is the default right now, when it is one of these. */
  current?: string
  value: ModelSelection
  onChange: (value: ModelSelection) => void
  hasDefault: boolean
  disabled?: boolean
}) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const [manual, setManual] = useState('')
  const [showUnsorted, setShowUnsorted] = useState(false)
  const known = new Set(rows.map(row => row.id))
  // Typed IDs join the list, so they can be unpicked like any other.
  const all: ModelChoiceRow[] = [
    ...[...new Set([...value.ids, ...existing])]
      .filter(id => !known.has(id))
      .map(id => ({ id, recommended: false, unsorted: false })),
    ...rows,
  ]
  const added = new Set(existing)
  const search = query.trim().toLowerCase()
  const matching = all.filter(row => row.id.toLowerCase().includes(search))
  const sorted = matching.filter(row => !row.unsorted)
  const unsorted = matching.filter(row => row.unsorted)
  // With nothing recognised, folding the rest away would hide the only choices.
  const openUnsorted = showUnsorted || Boolean(search) || !all.some(row => !row.unsorted)

  // Models nobody could place are picked one by one, never in bulk.
  const selectable = sorted.map(row => row.id).filter(id => !added.has(id))

  const select = (ids: string[], defaultId: string | null = value.defaultId) => {
    const kept = defaultId && (ids.includes(defaultId) || added.has(defaultId)) ? defaultId : null
    onChange({ ids, defaultId: kept ?? (hasDefault ? null : (ids[0] ?? null)) })
  }
  const toggle = (id: string) =>
    select(value.ids.includes(id) ? value.ids.filter(item => item !== id) : [...value.ids, id])
  const addManual = () => {
    const id = manual.trim()
    if (!id || added.has(id)) return
    if (!value.ids.includes(id)) select([...value.ids, id])
    setManual('')
  }

  const renderRow = ({ id, recommended }: ModelChoiceRow) => {
    const isAdded = added.has(id)
    const picked = value.ids.includes(id)
    const isDefault = value.defaultId ? value.defaultId === id : current === id
    return (
      <div
        key={id}
        className={`flex min-h-10 items-center gap-2 rounded-lg px-2.5 text-[13px] ${picked ? 'bg-[var(--accent)]' : 'hover:bg-[color-mix(in_srgb,var(--accent)_60%,transparent)]'}`}
      >
        <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 py-2">
          <input
            type="checkbox"
            className="size-4 shrink-0 accent-[var(--foreground)]"
            checked={picked || isAdded}
            disabled={disabled || isAdded}
            onChange={() => toggle(id)}
          />
          <span className="min-w-0 break-all">{id}</span>
          {recommended && <span className={tagClass}>{t('settings.modelChoice.recommended')}</span>}
        </label>
        {isAdded && (
          <span className="shrink-0 text-[12px] text-[var(--muted-foreground)]">{t('Added')}</span>
        )}
        {(picked || isAdded) &&
          (isDefault ? (
            <span className="shrink-0 text-[12px] font-medium">
              {t('settings.modelChoice.default')}
            </span>
          ) : (
            <button
              type="button"
              disabled={disabled}
              onClick={() => select(value.ids, id === current ? null : id)}
              className={`shrink-0 rounded px-1 text-[12px] text-[var(--muted-foreground)] ${textButton}`}
            >
              {t('Set as default')}
            </button>
          ))}
      </div>
    )
  }

  return (
    <div className="min-w-0 space-y-3">
      {rows.length > 8 && (
        <input
          type="search"
          aria-label={t('Search models…')}
          placeholder={t('Search models…')}
          className={inputClass}
          value={query}
          onChange={event => setQuery(event.target.value)}
        />
      )}
      {all.length > 0 && (
        <div className="max-h-80 overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)] p-1.5">
          {sorted.map(renderRow)}
          {unsorted.length > 0 && !openUnsorted && (
            <button
              type="button"
              onClick={() => setShowUnsorted(true)}
              className="w-full rounded-lg px-2.5 py-2 text-left text-[13px] text-[var(--muted-foreground)] hover:bg-[color-mix(in_srgb,var(--accent)_60%,transparent)] hover:text-[var(--foreground)]"
            >
              {t('settings.modelChoice.showUnsorted', { count: unsorted.length })}
            </button>
          )}
          {unsorted.length > 0 && openUnsorted && (
            <>
              <p className="px-2.5 pb-1 pt-2.5 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
                {t('settings.modelChoice.unsortedHint')}
              </p>
              {unsorted.map(renderRow)}
            </>
          )}
          {!matching.length && (
            <p className="p-2.5 text-[13px] text-[var(--muted-foreground)]">
              {t('No matching models')}
            </p>
          )}
        </div>
      )}
      <div className="flex max-w-xl gap-2">
        <input
          aria-label={t('settings.modelChoice.manual')}
          placeholder={t('settings.modelChoice.manual')}
          className={`${inputClass} min-w-0 flex-1 font-mono text-[13px] placeholder:font-sans`}
          value={manual}
          disabled={disabled}
          onChange={event => setManual(event.target.value)}
          // Whoever goes straight to the save button meant this ID as well.
          onBlur={addManual}
          onKeyDown={event => {
            if (event.key !== 'Enter') return
            event.preventDefault()
            addManual()
          }}
        />
        <button
          type="button"
          className={`${registryButton} shrink-0`}
          disabled={disabled || !manual.trim() || added.has(manual.trim())}
          onClick={addManual}
        >
          <Plus size={14} />
          {t('Add')}
        </button>
      </div>
      {all.length > 1 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-[var(--muted-foreground)]">
          <span role="status">
            {t('settings.modelImport.selected', { count: value.ids.length })}
          </span>
          <button
            type="button"
            disabled={disabled || !selectable.some(id => !value.ids.includes(id))}
            onClick={() => select([...new Set([...value.ids, ...selectable])])}
            className={textButton}
          >
            {t('settings.modelImport.selectFiltered')}
          </button>
          <button
            type="button"
            disabled={disabled || !value.ids.length}
            onClick={() => select([])}
            className={textButton}
          >
            {t('settings.modelImport.clear')}
          </button>
        </div>
      )}
    </div>
  )
}
