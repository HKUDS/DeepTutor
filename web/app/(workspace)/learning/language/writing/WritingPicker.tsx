'use client'

import { useEffect, useState, type CSSProperties } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'

export type WritingPickerItem = { value: string; label: string; detail?: string }

export function WritingPicker({ items, value, onChange, ariaLabel, placeholder, disabled = false, describedBy }: {
  items: WritingPickerItem[]
  value: string
  onChange: (value: string) => void
  ariaLabel: string
  placeholder: string
  disabled?: boolean
  describedBy?: string
}) {
  const [open, setOpen] = useState(false)
  const [placement, setPlacement] = useState<CSSProperties>()
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const selected = items.find(item => item.value === value)

  useEffect(() => {
    if (!open) return
    const menu = rootRef.current?.querySelector<HTMLElement>('[role="menu"]')
    const selectedItem = menu?.querySelector<HTMLElement>('[aria-current="page"]')
    if (!menu || !selectedItem) return
    selectedItem.focus({ preventScroll: true })
    const row = selectedItem.getBoundingClientRect()
    const viewport = menu.getBoundingClientRect()
    if (row.top < viewport.top) menu.scrollTop += row.top - viewport.top
    if (row.bottom > viewport.bottom) menu.scrollTop += row.bottom - viewport.bottom
  }, [open, rootRef])

  useEffect(() => {
    if (!open) return
    const menu = rootRef.current?.querySelector<HTMLElement>('[role="menu"]')
    const closeOnScroll = (event: Event) => {
      if (event.target instanceof Node && menu?.contains(event.target)) return
      setOpen(false)
    }
    const closeOnResize = () => setOpen(false)
    window.addEventListener('scroll', closeOnScroll, true)
    window.addEventListener('resize', closeOnResize)
    return () => {
      window.removeEventListener('scroll', closeOnScroll, true)
      window.removeEventListener('resize', closeOnResize)
    }
  }, [open, rootRef])

  function toggleMenu(trigger: HTMLButtonElement) {
    if (open) {
      setOpen(false)
      return
    }
    const anchor = trigger.getBoundingClientRect()
    // Fixed positioning keeps the popup clear of the independently scrolling
    // support panel and the rounded paper's overflow boundary.
    const above = anchor.top - 8
    const below = window.innerHeight - anchor.bottom - 8
    const preferredHeight = Math.min(288, items.reduce(
      (height, item) => height + (item.detail ? 54 : 36), 8,
    ))
    const opensAbove = below < preferredHeight && above > below
    const width = Math.min(anchor.width, window.innerWidth - 16)
    setPlacement({
      left: Math.max(8, Math.min(anchor.left, window.innerWidth - width - 8)),
      width,
      ...(opensAbove ? { bottom: window.innerHeight - anchor.top + 4 } : { top: anchor.bottom + 4 }),
      maxHeight: Math.max(0, Math.min(288, opensAbove ? above : below)),
    })
    setOpen(true)
  }

  return (
    <div ref={rootRef} className="relative min-w-0" onKeyDown={event => {
      if (open && event.key === 'Escape') event.preventDefault()
    }}>
      <button type="button" aria-label={ariaLabel} aria-haspopup="menu" aria-expanded={open}
        aria-describedby={describedBy}
        disabled={disabled || items.length === 0}
        onClick={event => toggleMenu(event.currentTarget)}
        className="flex min-h-11 w-full items-center justify-between gap-3 rounded-lg border border-input bg-background px-3 py-2 text-start text-sm text-foreground shadow-sm transition-colors enabled:hover:border-primary/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30 disabled:opacity-60">
        <span className="min-w-0 truncate">{selected?.label ?? placeholder}</span>
        <ChevronDown size={16} aria-hidden className={`shrink-0 text-muted-foreground transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div role="menu" aria-label={ariaLabel}
          className="fixed z-50 max-h-72 overflow-y-auto overscroll-contain rounded-xl border border-border bg-popover p-1 shadow-xl"
          style={placement}>
          {items.map(item => (
            <button key={item.value} type="button" role="menuitem"
              aria-label={item.detail ? `${item.label}, ${item.detail}` : undefined}
              aria-current={item.value === value ? 'page' : undefined}
              onClick={() => {
                onChange(item.value)
                setOpen(false)
                rootRef.current?.querySelector<HTMLElement>('[aria-haspopup="menu"]')?.focus({ preventScroll: !!placement })
              }}
              className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-start text-sm hover:bg-muted focus-visible:bg-muted focus-visible:outline-none">
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{item.label}</span>
                {item.detail && <span className="block truncate text-xs text-muted-foreground">{item.detail}</span>}
              </span>
              {item.value === value && <Check size={15} aria-hidden className="shrink-0 text-primary" />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
