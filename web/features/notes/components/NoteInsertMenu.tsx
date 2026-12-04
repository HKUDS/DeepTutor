'use client'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { FileText, Search, CornerDownLeft } from 'lucide-react'
import type { BlockPreviewKind } from '../model/block-previews'

export type NoteMenuItem = {
  key?: string
  title: string
  subtext?: string
  group?: string
  aliases?: string[]
  icon?: ReactNode
  shortcut?: string
  preview: BlockPreviewKind
  previewTitle?: string
  onItemClick: () => void
}

export default function NoteInsertMenu({
  items,
  selectedIndex,
  loadingState = 'loaded',
  onItemClick,
  onClose,
}: {
  items: NoteMenuItem[]
  selectedIndex?: number
  loadingState?: 'loading' | 'loaded'
  onItemClick?: (item: NoteMenuItem) => void
  onClose?: () => void
}) {
  const { t } = useTranslation()
  const root = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const [hover, setHover] = useState<{ index: number; signature: string } | null>(null)
  const signature = items.map(item => item.title).join('\n')
  const hoverIndex = hover?.signature === signature ? hover.index : null
  const index = Math.min(hoverIndex ?? selectedIndex ?? 0, items.length - 1)
  useEffect(() => {
    const reveal = () =>
      list.current
        ?.querySelector(`[data-index="${selectedIndex ?? 0}"]`)
        ?.scrollIntoView({ block: 'nearest' })
    reveal()
    const observer = new ResizeObserver(reveal)
    if (list.current) observer.observe(list.current)
    return () => observer.disconnect()
  }, [selectedIndex])
  useEffect(() => {
    const keyboard = (e: KeyboardEvent) => {
      if (e.key === 'Enter' && hoverIndex !== null && items[hoverIndex]) {
        e.preventDefault()
        e.stopPropagation()
        onItemClick?.(items[hoverIndex])
      }
      if (['ArrowUp', 'ArrowDown', 'Enter'].includes(e.key)) setHover(null)
    }
    document.addEventListener('keydown', keyboard, true)
    return () => document.removeEventListener('keydown', keyboard, true)
  }, [hoverIndex, items, onItemClick])
  return (
    <div
      ref={root}
      className="dt-note-insert-menu preview-inline"
      onMouseLeave={() => setHover(null)}
    >
      <div className="dt-note-menu-hint">
        <Search size={13} />
        {t('Type to filter blocks')}
      </div>
      <div
        ref={list}
        id="bn-suggestion-menu"
        className="dt-note-menu-items"
        role="listbox"
        aria-label={t('Insert block')}
      >
        {!items.length && (
          <p className="dt-note-hint">
            {t(loadingState === 'loaded' ? 'No matching blocks' : 'Loading…')}
          </p>
        )}
        {items.map((item, i) => (
          <div key={`${item.title}-${i}`}>
            {(i === 0 || item.group !== items[i - 1].group) && (
              <div className="dt-note-menu-group">{item.group || t('Pages')}</div>
            )}
            <button
              role="option"
              id={`bn-suggestion-menu-item-${i}`}
              aria-selected={i === index}
              aria-describedby={item.subtext ? `dt-note-menu-description-${i}` : undefined}
              data-index={i}
              className={i === index ? 'selected' : ''}
              onMouseEnter={() => setHover({ index: i, signature })}
              onMouseDown={e => e.preventDefault()}
              onClick={() => onItemClick?.(item)}
            >
              <span className="dt-note-menu-icon">{item.icon || <FileText size={19} />}</span>
              <span>{item.title}</span>
              {item.shortcut && <kbd>{item.shortcut}</kbd>}
            </button>
            {item.subtext && (
              <span className="sr-only" id={`dt-note-menu-description-${i}`}>
                {item.subtext}
              </span>
            )}
          </div>
        ))}
      </div>
      <footer>
        <button onMouseDown={e => e.preventDefault()} onClick={() => onClose?.()}>
          {t('Close menu')}
          <kbd>{t('esc')}</kbd>
        </button>
        <span>
          <CornerDownLeft size={12} />
          {t('Select')}
        </span>
      </footer>
    </div>
  )
}
