'use client'

import { useEffect, useId, useRef, type ReactNode } from 'react'
import { ArrowUp, BookOpen, Highlighter, Sparkles, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import styles from './writing-sheet.module.css'

const tabs = [
  { id: 'coach', label: 'languageCoach.title', Icon: Sparkles },
  { id: 'references', label: 'languageWriting.referenceShelf', Icon: BookOpen },
  { id: 'marks', label: 'languageWriting.myMarks', Icon: Highlighter },
] as const

export type WritingSupportTab = (typeof tabs)[number]['id']

export function WritingSupportPanel({ coach, references, marks, onReturnToDraft, active, onActiveChange }: {
  coach: ReactNode
  references: ReactNode
  marks?: ReactNode
  onReturnToDraft?: () => void
  active: WritingSupportTab
  onActiveChange: (tab: WritingSupportTab) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const visibleTabs = marks ? tabs : tabs.filter(tab => tab.id !== 'marks')

  useEffect(() => {
    const panel = dialogRef.current
    if (!panel) return
    const wide = matchMedia('(min-width: 1024px)')
    const sync = () => {
      if (panel.open) panel.close()
      if (wide.matches) panel.setAttribute('open', '')
    }
    sync()
    wide.addEventListener('change', sync)
    return () => wide.removeEventListener('change', sync)
  }, [])

  return (
    <dialog ref={dialogRef} id="writing-support" aria-label={t('languageWriting.supportTabs')}
      className={styles.supportRail}>
      <div className={`flex min-h-0 flex-col bg-card ${styles.supportCard}`}>
        <Button size="sm" variant="ghost" className="m-1.5 self-start lg:hidden"
          icon={onReturnToDraft ? <ArrowUp size={14} aria-hidden /> : <X size={14} aria-hidden />} onClick={() => {
            dialogRef.current?.close()
            onReturnToDraft?.()
          }}>
          {t(onReturnToDraft ? 'languageWriting.returnToDraft' : 'Close')}
        </Button>
      <div role="tablist" aria-label={t('languageWriting.supportTabs')}
        className={`grid shrink-0 border-b border-border px-2 ${marks ? 'grid-cols-3' : 'grid-cols-2'}`}>
        {visibleTabs.map(({ id: tab, label, Icon }, index) => (
          <button
            key={tab}
            id={`${id}-tab-${tab}`}
            type="button"
            role="tab"
            aria-selected={active === tab}
            aria-controls={`${id}-panel-${tab}`}
            aria-label={t(label)}
            title={t(label)}
            tabIndex={active === tab ? 0 : -1}
            className="flex min-w-0 items-center justify-center gap-1.5 border-b-2 border-transparent px-1 py-2.5 text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring aria-selected:border-primary aria-selected:font-medium aria-selected:text-primary"
            onClick={() => onActiveChange(tab)}
            onKeyDown={event => {
              if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
              event.preventDefault()
              const count = visibleTabs.length
              const nextIndex = event.key === 'Home' ? 0 : event.key === 'End' ? count - 1
                : (index + (event.key === 'ArrowRight' ? 1 : -1) + count) % count
              const next = visibleTabs[nextIndex].id
              onActiveChange(next)
              document.getElementById(`${id}-tab-${next}`)?.focus()
            }}
          >
            <Icon size={16} className="shrink-0" aria-hidden />
            <span className="truncate">{t(tab === 'coach' && marks ? 'languageWriting.coachShort' : label)}</span>
          </button>
        ))}
      </div>
      <div className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain">
        <div id={`${id}-panel-coach`} role="tabpanel" aria-labelledby={`${id}-tab-coach`}
          hidden={active !== 'coach'} className="p-4 lg:h-full">
          {coach ?? <p className="text-sm text-muted-foreground">{t('languageCoach.startDraft')}</p>}
        </div>
        <div id={`${id}-panel-references`} role="tabpanel" aria-labelledby={`${id}-tab-references`}
          hidden={active !== 'references'} className="p-4">
          {references}
        </div>
        {marks && (
          <div id={`${id}-panel-marks`} role="tabpanel" aria-labelledby={`${id}-tab-marks`}
            hidden={active !== 'marks'} className="p-4">{marks}</div>
        )}
      </div>
      </div>
    </dialog>
  )
}
