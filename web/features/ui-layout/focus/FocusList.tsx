'use client'

import Link from 'next/link'
import { useId, useState, type ReactNode } from 'react'
import { ChevronDown, Plus, Search, type LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import { formatRelativeTime } from '@/lib/relative-time'

export interface FocusListItem {
  key: string
  href: string
  title: string
  icon: LucideIcon
  /** What kind of thing it is, and what is worth knowing about it. */
  detail: ReactNode
  /** Seconds since the epoch. */
  updatedAt?: number
  /** 0 to 1. */
  progress?: number
}

/** One line per thing, newest first: what it is, how far along, when. */
export function FocusList({ items }: { items: readonly FocusListItem[] }) {
  const { i18n } = useTranslation()
  return (
    <ul className="dt-focus-list">
      {items.map(item => (
        <li key={item.key}>
          <Link href={item.href} prefetch={false} className="dt-focus-row">
            <item.icon size={18} strokeWidth={1.6} aria-hidden />
            <span className="dt-focus-row-title">{item.title}</span>
            <span className="dt-focus-row-detail">{item.detail}</span>
            {item.progress !== undefined && item.progress > 0 && (
              <span className="dt-focus-row-progress">
                <FocusMeter value={item.progress} />
                {Math.round(item.progress * 100)}%
              </span>
            )}
            {item.updatedAt ? (
              <time dateTime={new Date(item.updatedAt * 1000).toISOString()}>
                {formatRelativeTime(item.updatedAt, i18n.language)}
              </time>
            ) : (
              <time />
            )}
          </Link>
        </li>
      ))}
    </ul>
  )
}

export function FocusMeter({ value }: { value: number }) {
  return (
    <span aria-hidden className="dt-focus-meter">
      <span style={{ width: `${Math.round(Math.min(1, Math.max(0, value)) * 100)}%` }} />
    </span>
  )
}

export function FocusSearch({
  value,
  onChange,
  label,
}: {
  value: string
  onChange: (value: string) => void
  label: string
}) {
  return (
    <label className="dt-focus-search">
      <Search size={16} strokeWidth={1.7} aria-hidden />
      <input
        type="search"
        value={value}
        onChange={event => onChange(event.target.value)}
        placeholder={label}
        aria-label={label}
      />
    </label>
  )
}

export interface CreateChoice {
  key: string
  label: string
  description?: string
  icon: LucideIcon
  onSelect: () => void
}

/** 「New」 opens what can be made here, so making it takes one more click, not a page. */
export function FocusCreateMenu({ label, choices }: { label: string; choices: CreateChoice[] }) {
  const [open, setOpen] = useState(false)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const menuId = useId()
  if (!choices.length) return null
  return (
    <div ref={rootRef} className="dt-focus-create">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen(value => !value)}
        className="dt-page-action bg-[var(--primary)] text-[var(--primary-foreground)]"
      >
        <Plus size={16} strokeWidth={2} />
        <span>{label}</span>
        <ChevronDown size={14} strokeWidth={2} aria-hidden />
      </button>
      {open && (
        <div id={menuId} role="menu" aria-label={label} className="dt-popover dt-focus-create-panel">
          {choices.map(choice => (
            <button
              key={choice.key}
              type="button"
              role="menuitem"
              className="dt-menu-item"
              onClick={() => {
                setOpen(false)
                choice.onSelect()
              }}
            >
              <choice.icon size={18} strokeWidth={1.6} />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{choice.label}</span>
                {choice.description && (
                  <span className="mt-0.5 block text-xs text-[var(--muted-foreground)]">{choice.description}</span>
                )}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
