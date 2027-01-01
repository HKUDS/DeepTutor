'use client'

import { useState, type MouseEvent } from 'react'
import dynamic from 'next/dynamic'
import { useTranslation } from 'react-i18next'
import {
  MoreHorizontal,
  PanelLeft,
  Sparkles,
} from 'lucide-react'
import Tooltip from '@/shared/ui/Tooltip'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import { useShelfFeature } from '@/components/sidebar/PageBar'
import type { NotePage, NoteSummary } from '@/lib/notes-api'
const NotePageMenu = dynamic(() => import('./NotePageMenu'), { ssr: false })

export type NoteSaveStatus = 'Saved' | 'Saving…' | 'Unsaved changes' | 'Save failed'
/** Before the page is on screen there is nothing to call saved. */
export type NoteStatus = NoteSaveStatus | 'Loading…' | 'Load failed'

const NoteBreadcrumbs = dynamic(() => import('./NoteBreadcrumbs'), {
  ssr: false,
  loading: () => <div className="dt-note-breadcrumb" aria-hidden />,
})

export default function NoteTopBar({
  page,
  pages,
  invalidParents,
  status,
  busy,
  embedded,
  treeOpen,
  companionOpen,
  onToggleTree,
  onToggleCompanion,
  onNavigate,
  onOpenPage,
  onCreatePage,
  onMetadata,
  onInsertFavorite,
  onExport,
  onImport,
  onArchive,
  onDelete,
}: {
  page: NotePage | null
  pages: NoteSummary[]
  invalidParents: Set<string>
  status: NoteStatus
  busy: boolean
  embedded: boolean
  treeOpen: boolean
  companionOpen: boolean
  onToggleTree: () => void
  onToggleCompanion: () => void
  onNavigate: (event: MouseEvent<HTMLAnchorElement>, id: string) => void
  /** Opens another page from the page switcher, saving this one first. */
  onOpenPage: (id: string) => void
  onCreatePage: () => void
  onMetadata: (patch: Partial<NotePage>) => void
  onInsertFavorite: () => void
  onExport: (format: 'md' | 'docx' | 'anki') => void
  onImport?: () => void
  onArchive?: (page: NotePage) => void
  onDelete?: (page: NotePage) => void
}) {
  const { t } = useTranslation()
  const feature = useShelfFeature('/co-writer')
  const [open, setOpen] = useState(false)
  const menu = useMenuPopover<HTMLDivElement>(open, setOpen)
  return (
    <header className="dt-note-topbar">
      <Tooltip label={t(treeOpen ? 'Hide pages' : 'Show pages')} side="bottom">
        <button
          className="dt-note-icon-button"
          aria-label={t('Page tree')}
          aria-expanded={treeOpen}
          aria-controls="note-page-tree"
          onClick={onToggleTree}
        >
          <PanelLeft size={16} strokeWidth={1.7} />
        </button>
      </Tooltip>
      <NoteBreadcrumbs
        page={page}
        pages={pages}
        feature={feature}
        embedded={embedded}
        onNavigate={onNavigate}
        onOpenPage={onOpenPage}
        onCreatePage={onCreatePage}
      />
      <span
        className={`dt-note-status ${status === 'Save failed' || status === 'Load failed' ? 'is-error' : ''} ${status === 'Saved' ? 'is-idle' : ''}`}
        role="status"
      >
        {t(status)}
      </span>
      <button
        className={`dt-note-ask ${companionOpen ? 'is-active' : ''}`}
        aria-label={t('Ask Dito')}
        aria-pressed={companionOpen}
        onClick={onToggleCompanion}
      >
        <Sparkles size={14} strokeWidth={1.8} />
        <span className="dt-note-ask-label">{t('Ask Dito')}</span>
      </button>
      <div ref={menu} className="relative">
        <Tooltip label={t('More')} side="bottom" suppressed={open}>
          <button
            className="dt-note-icon-button"
            aria-label={t('More page actions')}
            aria-haspopup="menu"
            aria-expanded={open}
            disabled={!page || busy}
            onClick={() => setOpen(!open)}
          >
            <MoreHorizontal size={16} strokeWidth={1.7} />
          </button>
        </Tooltip>
        {open && page && (
          <NotePageMenu
            page={page}
            pages={pages}
            invalidParents={invalidParents}
            busy={busy}
            onClose={() => setOpen(false)}
            onMetadata={onMetadata}
            onInsertFavorite={onInsertFavorite}
            onExport={onExport}
            onImport={onImport}
            onArchive={onArchive}
            onDelete={onDelete}
          />
        )}
      </div>
    </header>
  )
}
