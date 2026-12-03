'use client'

import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  AlignVerticalJustifyCenter,
  ArrowLeft,
  Bookmark,
  Check,
  ChevronRight,
  Code2,
  CornerUpRight,
  FileDown,
  FileText,
  Focus,
  Pin,
  PinOff,
  Search,
} from 'lucide-react'
import type { NotePage, NoteSummary } from '@/lib/notes-api'
import { pageHasFlashcards } from '../model/flashcards'

export default function NotePageMenu({
  page, pages, invalidParents, busy, onClose, onMetadata, onInsertFavorite, onExport,
  focusMode = false, typewriterMode = false, sourceMode = false,
  onToggleFocusMode, onToggleTypewriterMode, onToggleSourceMode, onOpenSearch,
}: {
  page: NotePage
  pages: NoteSummary[]
  invalidParents: Set<string>
  busy: boolean
  onClose: () => void
  onMetadata: (patch: Partial<NotePage>) => void
  onInsertFavorite: () => void
  onExport: (format: 'md' | 'docx' | 'anki') => void
  focusMode?: boolean
  typewriterMode?: boolean
  sourceMode?: boolean
  onToggleFocusMode?: () => void
  onToggleTypewriterMode?: () => void
  onToggleSourceMode?: () => void
  onOpenSearch?: () => void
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
    .filter(p => p.id !== page?.id && !invalidParents.has(p.id))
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
          {(onOpenSearch || onToggleSourceMode || onToggleFocusMode || onToggleTypewriterMode) && (
            <>
              <div className="dt-menu-divider" />
              {onOpenSearch && (
                <button
                  role="menuitem"
                  className="dt-menu-item"
                  aria-keyshortcuts="Control+F"
                  onClick={() => {
                    onClose()
                    onOpenSearch()
                  }}
                >
                  <Search size={14} />
                  <span className="flex-1">{t('Find and replace')}</span>
                </button>
              )}
              {onToggleSourceMode && (
                <button
                  role="menuitemcheckbox"
                  aria-checked={sourceMode}
                  aria-keyshortcuts="Control+Slash"
                  className="dt-menu-item"
                  onClick={() => {
                    onClose()
                    onToggleSourceMode()
                  }}
                >
                  <Code2 size={14} />
                  <span className="flex-1">{t('Source code mode')}</span>
                  {sourceMode && <Check size={14} />}
                </button>
              )}
              {onToggleFocusMode && (
                <button
                  role="menuitemcheckbox"
                  aria-checked={focusMode}
                  className="dt-menu-item"
                  onClick={() => {
                    onClose()
                    onToggleFocusMode()
                  }}
                >
                  <Focus size={14} />
                  <span className="flex-1">{t('Focus mode')}</span>
                  {focusMode && <Check size={14} />}
                </button>
              )}
              {onToggleTypewriterMode && (
                <button
                  role="menuitemcheckbox"
                  aria-checked={typewriterMode}
                  className="dt-menu-item"
                  onClick={() => {
                    onClose()
                    onToggleTypewriterMode()
                  }}
                >
                  <AlignVerticalJustifyCenter size={14} />
                  <span className="flex-1">{t('Typewriter mode')}</span>
                  {typewriterMode && <Check size={14} />}
                </button>
              )}
            </>
          )}
          <div className="dt-menu-divider" />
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
        </>
      )}
    </div>
  )
}
