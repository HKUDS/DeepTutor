import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowLeft, Brackets, Highlighter, Lightbulb, TextSelect } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { WritingRange } from './writing-ranges'
import type { WritingMarkColor } from './api'
import { markColors } from './writing-marks'
import styles from './writing-sheet.module.css'

const actions = [
  { mode: 'paragraph', label: 'languageCoach.paragraph', shortLabel: 'languageCoach.paragraphShort', Icon: TextSelect },
  { mode: 'hint', label: 'languageCoach.hint', shortLabel: 'languageCoach.hintShort', Icon: Lightbulb },
  { mode: 'patterns', label: 'languageCoach.patterns', shortLabel: 'languageCoach.patternsShort', Icon: Brackets },
] as const

export type SelectionCoachAction = (typeof actions)[number]['mode']

export function SelectionCoachMenu({ editor, draft, range, onAction, onMark }: {
  editor: HTMLTextAreaElement
  draft: string
  range: WritingRange
  onAction: (action: SelectionCoachAction) => void
  onMark: (color: WritingMarkColor) => void
}) {
  const { t } = useTranslation()
  const marker = useRef<HTMLSpanElement>(null)
  const toolbar = useRef<HTMLDivElement>(null)
  const [point, setPoint] = useState<{ x: number; y: number }>()
  const [dismissed, setDismissed] = useState(false)
  const [choosingColor, setChoosingColor] = useState(false)
  const host = editor.parentElement

  useLayoutEffect(() => {
    const mountedToolbar = toolbar.current
    if (!mountedToolbar) return
    const controls: HTMLDivElement = mountedToolbar
    const viewport = editor.closest('[data-feature-page]')
    function measure() {
      const clip = viewport?.getBoundingClientRect()
      const toolbarHeight = parseFloat(getComputedStyle(editor).getPropertyValue('--writing-toolbar-height')) || 0
      const top = Math.max(0, (clip?.top ?? 0) + toolbarHeight)
      const bottom = Math.min(window.innerHeight, clip?.bottom ?? window.innerHeight)
      const rect = Array.from(marker.current?.getClientRects() ?? []).findLast(
        part => part.width > 0 && part.bottom > top && part.top < bottom,
      )
      if (!rect) {
        setPoint(undefined)
        return
      }
      const { offsetWidth: width, offsetHeight: height } = controls
      const above = rect.bottom + height + 6 > bottom
      const paperStart = editor.getBoundingClientRect().left + 8
      setPoint({
        x: Math.max(8, Math.min(Math.max(paperStart, rect.right - width), window.innerWidth - width - 8)),
        y: Math.max(top + 4, Math.min(above ? rect.top - height - 6 : rect.bottom + 6, bottom - height - 4)),
      })
    }
    function dismissOutside(event: PointerEvent) {
      if (event.target instanceof Node && !controls.contains(event.target)) setDismissed(true)
    }
    function dismissOnEscape(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      if (controls.contains(document.activeElement)) editor.focus({ preventScroll: true })
      setDismissed(true)
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(editor)
    observer.observe(controls)
    window.addEventListener('scroll', measure, true)
    window.addEventListener('resize', measure)
    document.addEventListener('pointerdown', dismissOutside)
    document.addEventListener('keydown', dismissOnEscape)
    return () => {
      observer.disconnect()
      window.removeEventListener('scroll', measure, true)
      window.removeEventListener('resize', measure)
      document.removeEventListener('pointerdown', dismissOutside)
      document.removeEventListener('keydown', dismissOnEscape)
    }
  }, [editor, draft, range.start, range.end])

  if (!host) return null
  return createPortal(
    <>
      <div className={styles.selectionLayer} dir="auto" aria-hidden="true">
        {draft.slice(0, range.start)}
        <span ref={marker}>{draft.slice(range.start, range.end)}</span>
        {draft.slice(range.end)}
      </div>
      <div ref={toolbar} role="group" aria-label={t('languageCoach.selectionTools')}
        className="fixed z-40 flex w-max max-w-[calc(100vw-1rem)] flex-wrap gap-0.5 rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-md"
        style={{ left: point?.x ?? 0, top: point?.y ?? 0, visibility: point && !dismissed ? 'visible' : 'hidden' }}>
        {choosingColor ? (
          <>
            <button type="button" aria-label={t('languageWriting.toolbar')} onClick={() => setChoosingColor(false)}
              className="grid min-h-8 w-7 place-items-center rounded-md hover:bg-muted focus-visible:outline-ring">
              <ArrowLeft size={14} aria-hidden />
            </button>
            {markColors.map(({ color, label, dot }, index) => (
              <button key={color} type="button" autoFocus={index === 0} onClick={() => onMark(color)}
                className="inline-flex min-h-8 items-center gap-1 rounded-md px-1.5 text-xs font-medium hover:bg-muted focus-visible:outline focus-visible:outline-ring">
                <span className={`size-2 rounded-full ${dot}`} aria-hidden />{t(label)}
              </button>
            ))}
          </>
        ) : <>
        {actions.map(({ mode, label, shortLabel, Icon }) => (
          <button key={mode} type="button" aria-label={t(label)} title={t(label)}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-md px-2 text-xs font-medium hover:bg-muted focus-visible:outline focus-visible:outline-ring"
            onClick={() => onAction(mode)}>
            <Icon size={14} className="shrink-0 text-muted-foreground" aria-hidden />
            {t(shortLabel)}
          </button>
        ))}
          <button type="button" onClick={() => setChoosingColor(true)}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-md px-2 text-xs font-medium hover:bg-muted focus-visible:outline focus-visible:outline-ring">
            <Highlighter size={14} className="text-muted-foreground" aria-hidden />{t('languageWriting.markAction')}
          </button>
        </>}
      </div>
    </>, host,
  )
}
