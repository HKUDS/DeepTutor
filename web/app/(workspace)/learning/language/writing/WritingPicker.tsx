'use client'

import { useState } from 'react'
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
  const [placement, setPlacement] = useState<{ above: boolean; maxHeight: number }>()
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const selected = items.find(item => item.value === value)

  function toggleMenu(trigger: HTMLButtonElement) {
    if (open) {
      setOpen(false)
      return
    }
    const dialog = trigger.closest('dialog')
    if (dialog) {
      const bounds = dialog.getBoundingClientRect()
      const anchor = trigger.getBoundingClientRect()
      const above = anchor.top - Math.max(bounds.top, 0) - 8
      const below = Math.min(bounds.bottom, window.innerHeight) - anchor.bottom - 8
      const preferredHeight = Math.min(288, items.reduce(
        (height, item) => height + (item.detail ? 54 : 36), 8,
      ))
      const opensAbove = below < preferredHeight && above > below
      setPlacement({ above: opensAbove, maxHeight: Math.max(0, opensAbove ? above : below) })
    }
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
          className={`absolute inset-x-0 z-30 max-h-72 overflow-y-auto rounded-xl border border-border bg-popover p-1 shadow-xl ${placement?.above ? 'bottom-full mb-1' : 'top-full mt-1'}`}
          style={placement ? { maxHeight: `min(18rem, ${placement.maxHeight}px)` } : undefined}>
          {items.map(item => (
            <button key={item.value} type="button" role="menuitem"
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
