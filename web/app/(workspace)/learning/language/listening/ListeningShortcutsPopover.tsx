'use client'

import { Keyboard } from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import styles from './listening.module.css'

interface ShortcutRow {
  keys: readonly string[]
  labelKey: string
  separator?: string
}

const HOVER_CLOSE_DELAY_MS = 120

const SHORTCUT_ROWS: readonly ShortcutRow[] = [
  { keys: ['Space'], labelKey: 'languageLearning.listening.shortcutPlayPause' },
  { keys: ['←', '→'], labelKey: 'languageLearning.listening.shortcutPrevNext', separator: '/' },
  { keys: ['R'], labelKey: 'languageLearning.listening.shortcutReplayCaption' },
  { keys: ['L'], labelKey: 'languageLearning.listening.shortcutLoopCaption' },
  { keys: ['H'], labelKey: 'languageLearning.listening.shortcutToggleCaptions' },
  { keys: ['[', ']'], labelKey: 'languageLearning.listening.shortcutPlaybackRate', separator: '/' },
  { keys: ['A', 'B'], labelKey: 'languageLearning.listening.shortcutRangeEndpoints', separator: '/' },
  { keys: ['Esc'], labelKey: 'languageLearning.listening.shortcutExitRange' },
  { keys: ['?'], labelKey: 'languageLearning.listening.shortcutShowHelp' },
]

const DICTATION_SHORTCUT_ROWS: readonly ShortcutRow[] = [
  { keys: ['Space'], labelKey: 'languageLearning.listening.dictationShortcutNextWord' },
  { keys: ['Tab'], labelKey: 'languageLearning.listening.replay' },
  { keys: ['Esc'], labelKey: 'languageLearning.listening.dictationPlayPause' },
  { keys: ['↵'], labelKey: 'languageLearning.listening.dictationShortcutCheckNext' },
  { keys: ['Ctrl/⌘', '↵'], labelKey: 'languageLearning.listening.reveal', separator: '+' },
  { keys: ['Alt', '←/→'], labelKey: 'languageLearning.listening.dictationShortcutPrevNext', separator: '+' },
  { keys: ['Alt', '[/]'], labelKey: 'languageLearning.listening.dictationShortcutRate', separator: '+' },
]

export function ListeningShortcutsPopover({
  mode = 'listening',
  pinned,
  onPinnedChange,
}: {
  mode?: 'listening' | 'dictation'
  pinned: boolean
  onPinnedChange: (next: boolean) => void
}) {
  const { t } = useTranslation()
  const rows = mode === 'dictation' ? DICTATION_SHORTCUT_ROWS : SHORTCUT_ROWS
  const panelId = useId()
  const rootRef = useRef<HTMLDivElement>(null)
  const closeTimerRef = useRef<number | null>(null)
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)
  const [align, setAlign] = useState<'start' | 'end'>('start')
  const open = pinned || hovered || focused
  const title = t('languageLearning.listening.shortcutsTitle')

  const alignPopover = useCallback((panel: HTMLDivElement | null) => {
    if (!panel?.parentElement) return
    const rect = panel.parentElement.getBoundingClientRect()
    const popoverWidth = Math.min(384, window.innerWidth - 32)
    setAlign(rect.left + popoverWidth > window.innerWidth - 16 ? 'end' : 'start')
  }, [])

  useEffect(() => () => {
    if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current)
  }, [])

  useEffect(() => {
    if (!pinned) return
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null
      if (target && rootRef.current?.contains(target)) return
      onPinnedChange(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [onPinnedChange, pinned])

  function cancelHoverClose() {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current)
      closeTimerRef.current = null
    }
  }

  function handleMouseEnter() {
    cancelHoverClose()
    setHovered(true)
  }

  function handleMouseLeave() {
    cancelHoverClose()
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null
      setHovered(false)
    }, HOVER_CLOSE_DELAY_MS)
  }

  return (
    <div
      ref={rootRef}
      className="relative"
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) {
          setFocused(false)
        }
      }}
    >
      <button
        type="button"
        aria-label={title}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        className="grid size-9 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring aria-expanded:bg-muted aria-expanded:text-foreground"
        onFocus={() => setFocused(true)}
        onClick={() => onPinnedChange(!pinned)}
      >
        <Keyboard size={18} aria-hidden />
      </button>

      {open && (
        <div
          ref={alignPopover}
          id={panelId}
          role="region"
          aria-label={title}
          data-align={align}
          className={`dt-popover ${styles.shortcutsPopover}`}
        >
          <div className="mb-3 border-b border-border/70 pb-2.5">
            <p className="text-sm font-semibold text-foreground">{title}</p>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              {t('languageLearning.listening.shortcutsDescription')}
            </p>
          </div>
          <ul className="divide-y divide-border/60">
            {rows.map(row => (
              <li key={row.labelKey} className="flex items-center justify-between gap-4 py-2 first:pt-0 last:pb-0">
                <span className="text-[13px] leading-snug text-foreground">{t(row.labelKey)}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  {row.keys.map((key, index) => (
                    <span key={key} className="inline-flex items-center gap-1.5">
                      {index > 0 && row.separator && (
                        <span aria-hidden className="text-xs text-muted-foreground">{row.separator}</span>
                      )}
                      <kbd className="inline-flex min-w-7 items-center justify-center rounded-md border border-border bg-muted/60 px-2 py-0.5 font-mono text-xs font-medium text-foreground shadow-[0_1px_0_0_var(--border)]">
                        {key}
                      </kbd>
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
