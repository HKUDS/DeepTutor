'use client'

import { Ellipsis, ExternalLink } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'

export function ListeningSourceMenu({ url }: { url: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const label = t('More actions')

  return (
    <div
      ref={rootRef}
      className="relative"
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
    >
      <button
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        className="grid size-9 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
        onClick={() => setOpen(value => !value)}
      >
        <Ellipsis size={18} aria-hidden />
      </button>
      {open && (
        <div role="menu" aria-label={label} className="dt-popover w-48">
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            role="menuitem"
            tabIndex={-1}
            className="dt-menu-item"
            onClick={() => {
              setOpen(false)
              rootRef.current?.querySelector('button')?.focus()
            }}
          >
            <ExternalLink size={15} aria-hidden />
            {t('languageLearning.listening.openOriginal')}
          </a>
        </div>
      )}
    </div>
  )
}
