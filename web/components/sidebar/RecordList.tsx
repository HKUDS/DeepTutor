'use client'

import Link from 'next/link'
import { useLayoutEffect, useState, type ReactNode } from 'react'
import { ArrowDownUp, Check, ChevronDown, ChevronRight, ListFilter, Search, X, type LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { formatMonth, formatRelativeTime, getDayGroupKey, type DayGroupKey } from '@/lib/relative-time'
import { browserStorage } from '@/shared/storage'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import Tooltip from '@/shared/ui/Tooltip'

export type RecordSort = 'updatedAt' | 'createdAt'

const GROUP_LABELS: Record<Exclude<DayGroupKey, 'earlier'>, string> = {
  today: 'Today',
  this_week: 'Within a week',
}
const PAGE = 30

/**
 * View state of one sidebar record list: order (remembered per list), the
 * search term and how far the list has been expanded.
 */
export function useRecordView(storageKey: string) {
  const [sort, setSortState] = useState<RecordSort>('updatedAt')
  const [query, setQueryState] = useState('')
  const [searching, setSearching] = useState(false)
  const [limit, setLimit] = useState(PAGE)
  useLayoutEffect(() => {
    if (browserStorage.readRaw('local', storageKey) === 'createdAt') {
      // Restore the view preference before paint, without changing any record.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setSortState('createdAt')
    }
  }, [storageKey])
  return {
    sort,
    query,
    searching,
    limit,
    setSort(value: RecordSort) {
      setSortState(value)
      setLimit(PAGE)
      browserStorage.writeRaw('local', storageKey, value)
    },
    setQuery(value: string) {
      setQueryState(value)
      setLimit(PAGE)
    },
    setSearching(open: boolean) {
      setSearching(open)
      if (!open) setQueryState('')
    },
    more: () => setLimit(value => value + PAGE),
    resetLimit: () => setLimit(PAGE),
  }
}
export type RecordView = ReturnType<typeof useRecordView>

/** Rows newest first under Today / Within a week, then one group per month. */
export function groupByDay<T>(rows: readonly T[], time: (row: T) => number) {
  const groups = Map.groupBy(rows, row => {
    const day = getDayGroupKey(time(row))
    if (day !== 'earlier') return day
    const date = new Date(time(row) * 1000)
    return `${date.getFullYear()}-${date.getMonth()}`
  })
  return [...groups].map(([key, items]) => ({
    key,
    label: key === 'today' || key === 'this_week' ? GROUP_LABELS[key] : null,
    items,
  }))
}

/** One icon in a record header that opens a pick-one menu. */
function RecordMenu<T extends string>({
  label,
  icon: Icon,
  options,
  value,
  onChange,
  active = false,
}: {
  label: string
  icon: LucideIcon
  options: readonly { value: T; label: string }[]
  value: T
  onChange: (value: T) => void
  /** Marks the icon while the choice narrows the list. */
  active?: boolean
}) {
  const [open, setOpen] = useState(false)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const current = options.find(option => option.value === value)?.label
  return (
    <div ref={rootRef}>
      <Tooltip label={label} description={active ? current : undefined} suppressed={open}>
        <button
          type="button"
          className={`dt-nav-icon ${active ? 'is-active' : ''}`}
          aria-label={label}
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen(previous => !previous)}
        >
          <Icon size={14} strokeWidth={1.7} />
        </button>
      </Tooltip>
      {open && (
        <div role="menu" aria-label={label} className="dt-popover dt-record-menu">
          <div className="dt-menu-label">{label}</div>
          {options.map(option => (
            <button
              key={option.value}
              type="button"
              role="menuitemradio"
              aria-checked={value === option.value}
              className="dt-menu-item"
              onClick={() => {
                onChange(option.value)
                setOpen(false)
              }}
            >
              <span className="min-w-0 flex-1">{option.label}</span>
              {value === option.value && <Check size={14} strokeWidth={2} />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export interface RecordFilter<T extends string> {
  label: string
  options: readonly { value: T; label: string }[]
  value: T
  /** The choice that hides nothing. */
  none: T
  onChange: (value: T) => void
}

/** One list's title with its filter, order and search controls on the right. */
export function RecordHeader<T extends string = string>({
  title,
  count,
  view,
  searchLabel,
  sorts = ['updatedAt', 'createdAt'],
  filter,
  allHref,
}: {
  title: string
  count?: number
  /** The page that lists every record, linked beside the title. */
  allHref?: string
  view: RecordView
  searchLabel: string
  sorts?: RecordSort[]
  filter?: RecordFilter<T>
}) {
  const { t } = useTranslation()
  const close = () => view.setSearching(false)
  return (
    <div className="dt-record-header">
      <div className="dt-navigation-heading">
        <h2>
          {title}
          {count !== undefined && <span className="dt-navigation-count">{count}</span>}
        </h2>
        <div className="dt-navigation-actions">
          {allHref && (
            <Link href={allHref} prefetch={false} className="dt-navigation-view-all">
              {t('navigation.viewAll')}
              <ChevronRight size={12} strokeWidth={1.8} aria-hidden />
            </Link>
          )}
          {filter && (
            <RecordMenu
              label={filter.label}
              icon={ListFilter}
              options={filter.options}
              value={filter.value}
              onChange={filter.onChange}
              active={filter.value !== filter.none}
            />
          )}
          {sorts.length > 1 && (
            <RecordMenu
              label={t('navigation.sortRecords')}
              icon={ArrowDownUp}
              options={sorts.map(value => ({
                value,
                label: t(value === 'updatedAt' ? 'navigation.lastActive' : 'navigation.createdTime'),
              }))}
              value={view.sort}
              onChange={view.setSort}
            />
          )}
          <Tooltip label={searchLabel}>
            <button
              type="button"
              className={`dt-nav-icon ${view.searching ? 'is-active' : ''}`}
              aria-label={searchLabel}
              aria-expanded={view.searching}
              onClick={() => view.setSearching(!view.searching)}
            >
              <Search size={14} strokeWidth={1.7} />
            </button>
          </Tooltip>
        </div>
      </div>
      {view.searching && (
        <label className="dt-record-search">
          <Search size={13} strokeWidth={1.7} aria-hidden />
          <input
            autoFocus
            type="search"
            aria-label={searchLabel}
            placeholder={searchLabel}
            value={view.query}
            onChange={event => view.setQuery(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Escape') close()
            }}
          />
          <button type="button" aria-label={t('navigation.clearSearch')} onClick={close}>
            <X size={13} strokeWidth={1.8} />
          </button>
        </label>
      )}
    </div>
  )
}

/** Relative time at the right edge of a record row; the exact time on hover. */
export function RecordTime({ seconds, className = '' }: { seconds: number; className?: string }) {
  const { i18n } = useTranslation()
  return (
    <time
      className={`dt-record-time ${className}`}
      dateTime={new Date(seconds * 1000).toISOString()}
      title={new Date(seconds * 1000).toLocaleString(i18n.language)}
    >
      {formatRelativeTime(seconds, i18n.language)}
    </time>
  )
}

/** Day groups, an empty state and "Show more", shared by every record list. */
export function RecordGroups<T>({
  rows,
  view,
  time,
  renderRow,
  lead,
  empty,
}: {
  rows: readonly T[]
  view: RecordView
  time: (row: T) => number
  renderRow: (row: T) => ReactNode
  /** Rows shown above the day groups regardless of time (pinned ones). */
  lead?: { label: string; rows: readonly T[] }
  empty?: ReactNode
}) {
  const { t, i18n } = useTranslation()
  const shown = rows.slice(0, view.limit)
  return (
    <>
      {lead && lead.rows.length > 0 && (
        <section className="dt-record-group">
          <h2>{lead.label}</h2>
          {lead.rows.map(renderRow)}
        </section>
      )}
      {groupByDay(shown, time).map(({ key, label, items }) => (
        <section className={`dt-record-group ${label ? '' : 'is-month'}`} key={key}>
          <h2>{label ? t(label) : formatMonth(time(items[0]), i18n.language)}</h2>
          {items.map(renderRow)}
        </section>
      ))}
      {!rows.length && !lead?.rows.length && empty}
      {rows.length > view.limit && (
        <button type="button" className="dt-navigation-row w-full" onClick={view.more}>
          <ChevronDown size={15} />
          {t('Show more')}
        </button>
      )}
    </>
  )
}
