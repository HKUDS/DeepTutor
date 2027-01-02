'use client'

import dynamic from 'next/dynamic'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, Bookmark, Check, ChevronRight, CornerUpRight, FileDown, FileText, Pin, PinOff, Upload } from 'lucide-react'
import type { NotePage, NoteSummary } from '@/lib/notes-api'
import { pageHasFlashcards } from '../model/flashcards'

const NotePageActions = dynamic(() => import('./NotePageActions'), { ssr: false })

export default function NotePageMenu({
  page, pages, invalidParents, busy, onClose, onMetadata, onInsertFavorite, onExport, onImport, onArchive, onDelete,
}: {
  page: NotePage
  pages: NoteSummary[]
  invalidParents: Set<string>
  busy: boolean
  onClose: () => void
  onMetadata: (patch: Partial<NotePage>) => void
  onInsertFavorite: () => void
  onExport: (format: 'md' | 'docx' | 'anki') => void
  onImport?: () => void
  onArchive?: (page: NotePage) => void
  onDelete?: (page: NotePage) => void
}) {
  const { t } = useTranslation()
  const [moving, setMoving] = useState(false)
  const [query, setQuery] = useState('')
  const menuRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // The parent can open before this on-demand chunk has mounted.
    menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]:not(:disabled)')?.focus()
  }, [])
  const targets = pages
    .filter(p => !p.archived && p.id !== page?.id && !invalidParents.has(p.id))
    .filter(p => (p.title || '').toLowerCase().includes(query.trim().toLowerCase()))
  const move = (parent_id: string | null) => {
    onClose()
    onMetadata({ parent_id })
  }
  return (
    <div ref={menuRef} className="dt-popover dt-note-page-menu" role="menu">
      {moving ? (
        <>
          <button role="menuitem" className="dt-menu-item is-quiet" onClick={() => setMoving(false)}>
            <ArrowLeft size={14} />
            {t('Move to')}
          </button>
          <input
            className="dt-note-menu-search"
            aria-label={t('Search pages')}
            placeholder={t('Search pages…')}
            value={query}
            autoFocus
            onChange={e => setQuery(e.target.value)}
          />
          <div className="dt-note-move-list">
            {!query.trim() && (
              <button
                role="menuitem"
                className="dt-menu-item"
                disabled={busy}
                onClick={() => move(null)}
              >
                <FileText size={14} />
                <span className="flex-1 truncate">{t('Top level')}</span>
                {!page.parent_id && <Check size={14} />}
              </button>
            )}
            {targets.map(target => (
              <button
                key={target.id}
                role="menuitem"
                className="dt-menu-item"
                disabled={busy}
                onClick={() => move(target.id)}
              >
                <span className="dt-note-menu-glyph" aria-hidden>
                  {target.icon || <FileText size={14} />}
                </span>
                <span className="flex-1 truncate">{target.title || t('Untitled')}</span>
                {page.parent_id === target.id && <Check size={14} />}
              </button>
            ))}
            {!targets.length && query.trim() && (
              <p className="dt-note-menu-empty">{t('No matching pages')}</p>
            )}
          </div>
        </>
      ) : (
        <>
          <button
            role="menuitem"
            className="dt-menu-item"
            disabled={busy}
            onClick={() => {
              onClose()
              onMetadata({ pinned: !page.pinned })
            }}
          >
            {page.pinned ? <PinOff size={14} /> : <Pin size={14} />}
            {t(page.pinned ? 'Unpin' : 'Pin to top')}
          </button>
          <button
            role="menuitem"
            className="dt-menu-item"
            disabled={busy}
            onClick={() => setMoving(true)}
          >
            <CornerUpRight size={14} />
            <span className="flex-1">{t('Move to')}</span>
            <ChevronRight size={13} className="opacity-50" />
          </button>
          <button
            role="menuitem"
            className="dt-menu-item"
            onClick={() => {
              onClose()
              onInsertFavorite()
            }}
          >
            <Bookmark size={14} />
            {t('Insert favorite')}
          </button>
          <div className="dt-menu-divider" />
          {onImport && (
            <button
              role="menuitem"
              className="dt-menu-item"
              onClick={() => {
                onClose()
                onImport()
              }}
            >
              <Upload size={14} />
              {t('Import document')}
            </button>
          )}
          <button
            role="menuitem"
            className="dt-menu-item"
            onClick={() => {
              onClose()
              onExport('md')
            }}
          >
            <FileDown size={14} />
            {t('Export Markdown')}
          </button>
          <button
            role="menuitem"
            className="dt-menu-item"
            onClick={() => {
              onClose()
              onExport('docx')
            }}
          >
            <FileDown size={14} />
            <span className="flex-1">{t('Export Word')}</span>
          </button>
          {pageHasFlashcards(page.blocks) && (
            <button
              role="menuitem"
              className="dt-menu-item"
              onClick={() => {
                onClose()
                onExport('anki')
              }}
            >
              <FileDown size={14} />
              {t('Export flashcards (Anki)')}
            </button>
          )}
          <p className="dt-note-menu-note">
            {t('Word export keeps text and source links; interactive blocks become static.')}
          </p>
          {(onDelete || onArchive) && (
            <>
              <div className="dt-menu-divider" />
              <NotePageActions
                current
                page={page}
                archived={page.archived}
                hasChildren={pages.some(p => p.parent_id === page.id)}
                onArchive={onArchive && (() => {
                  onClose()
                  onArchive(page)
                })}
                onDelete={onDelete && (() => {
                  onClose()
                  onDelete(page)
                })}
              />
            </>
          )}
        </>
      )}
    </div>
  )
}
