'use client'

import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { ChevronDown, type LucideIcon } from 'lucide-react'

export interface MobileSectionOption<K extends string = string> {
  key: K
  label: string
  Icon: LucideIcon
  count?: number
}

/**
 * Mobile section chooser used where a tab strip would wrap into several rows.
 * Desktop keeps its one-line tabs; phones get one compact trigger and a
 * two-column bottom sheet with full labels and comfortable tap targets.
 */
export function MobileSectionPicker<K extends string>({
  options,
  value,
  onChange,
}: {
  options: MobileSectionOption<K>[]
  value: K
  onChange: (key: K) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const dialogRef = useRef<HTMLDivElement>(null)
  const titleId = useId()
  const active = options.find(option => option.key === value) ?? options[0]

  useEffect(() => {
    if (!open) return
    const desktop = window.matchMedia('(min-width: 768px)')
    const closeOnDesktop = () => {
      if (desktop.matches) setOpen(false)
    }
    closeOnDesktop()
    desktop.addEventListener('change', closeOnDesktop)
    return () => desktop.removeEventListener('change', closeOnDesktop)
  }, [open])

  useEffect(() => {
    if (!open) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const focusTimer = window.setTimeout(() => {
      const selected = dialogRef.current?.querySelector<HTMLButtonElement>(
        '[aria-pressed="true"]'
      )
      ;(selected ?? dialogRef.current)?.focus()
    }, 0)
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
        return
      }
      if (event.key !== 'Tab' || !dialogRef.current) return
      const focusable = Array.from(
        dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled])')
      )
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      window.clearTimeout(focusTimer)
      document.removeEventListener('keydown', onKeyDown)
      document.body.style.overflow = previousOverflow
      triggerRef.current?.focus()
    }
  }, [open])

  if (!active) return null

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
        aria-expanded={open}
        className="flex h-14 w-full items-center gap-[11px] rounded-[14px] border border-[var(--border)] bg-[var(--card)] px-3 text-left shadow-[0_1px_2px_rgba(15,15,15,0.03)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] md:hidden"
      >
        <span
          className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[9px] text-[var(--primary)]"
          style={{ backgroundColor: 'color-mix(in srgb, var(--primary) 10%, transparent)' }}
        >
          <active.Icon size={16} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[10.5px] font-semibold uppercase tracking-[0.12em] text-[var(--muted-foreground)]">
            {t('Section')}
          </span>
          <span className="block truncate text-[13.5px] font-semibold text-[var(--foreground)]">
            {active.label}
            {typeof active.count === 'number' ? (
              <span className="text-[12px] font-medium text-[var(--muted-foreground)]">
                {' '}
                · {active.count}
              </span>
            ) : null}
          </span>
        </span>
        <ChevronDown size={16} className="shrink-0 opacity-65" aria-hidden="true" />
      </button>

      {open && typeof document !== 'undefined'
        ? createPortal(
            <div className="fixed inset-0 z-[130] md:hidden">
              <div
                aria-hidden="true"
                onClick={() => setOpen(false)}
                className="absolute inset-0 bg-[rgba(15,15,15,0.38)]"
              />
              <div
                ref={dialogRef}
                role="dialog"
                aria-modal="true"
                aria-labelledby={titleId}
                tabIndex={-1}
                className="absolute inset-x-0 bottom-0 rounded-t-[22px] bg-[var(--card)] px-3.5 pb-[calc(18px+env(safe-area-inset-bottom,0px))] pt-2.5 shadow-[0_-18px_44px_-14px_rgba(15,15,15,0.28)] outline-none"
              >
                <div className="mx-auto mb-2.5 h-1 w-[38px] rounded-full bg-[var(--foreground)]/15" />
                <div className="mb-2.5 flex items-center justify-between">
                  <strong id={titleId} className="text-[15px] font-semibold text-[var(--foreground)]">
                    {t('Section')}
                  </strong>
                  <span className="text-[12px] text-[var(--muted-foreground)]">
                    {t('{{count}} sections', { count: options.length })}
                  </span>
                </div>
                <div className="grid max-h-[65vh] grid-cols-2 gap-[7px] overflow-y-auto overscroll-contain">
                  {options.map(option => {
                    const selected = option.key === value
                    const Icon = option.Icon
                    return (
                      <button
                        key={option.key}
                        type="button"
                        aria-pressed={selected}
                        onClick={() => {
                          onChange(option.key)
                          setOpen(false)
                        }}
                        className="flex h-[54px] min-w-0 items-center gap-2 overflow-hidden rounded-[12px] border border-[var(--border)] bg-[var(--background)] px-2.5 text-left text-[12.5px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                        style={
                          selected
                            ? {
                                borderColor: 'color-mix(in srgb, var(--primary) 35%, transparent)',
                                backgroundColor:
                                  'color-mix(in srgb, var(--primary) 8%, var(--card))',
                              }
                            : undefined
                        }
                      >
                        <span
                          className={`inline-flex h-[26px] w-[26px] shrink-0 items-center justify-center rounded-lg ${
                            selected
                              ? 'bg-[var(--primary)] text-[var(--primary-foreground)]'
                              : 'text-[var(--muted-foreground)]'
                          }`}
                          style={
                            selected
                              ? undefined
                              : {
                                  backgroundColor:
                                    'color-mix(in srgb, var(--foreground) 5%, transparent)',
                                }
                          }
                        >
                          <Icon size={14} />
                        </span>
                        <span className="line-clamp-2 min-w-0 flex-1 leading-[1.18] text-[var(--foreground)]">
                          {option.label}
                        </span>
                        {typeof option.count === 'number' ? (
                          <span
                            className={`shrink-0 text-[11px] tabular-nums ${
                              selected
                                ? 'font-semibold text-[var(--primary)]'
                                : 'text-[var(--muted-foreground)]'
                            }`}
                          >
                            {option.count}
                          </span>
                        ) : null}
                      </button>
                    )
                  })}
                </div>
              </div>
            </div>,
            document.body
          )
        : null}
    </>
  )
}
