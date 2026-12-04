'use client'

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import {
  Bold,
  BookOpen,
  Bookmark,
  CalendarDays,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  ClipboardPaste,
  ClipboardType,
  Code,
  Copy,
  ExternalLink,
  FileText,
  Heading1,
  Heading2,
  Heading3,
  Heading4,
  Heading5,
  Heading6,
  Highlighter,
  Info,
  Italic,
  Languages,
  Link2,
  List,
  ListOrdered,
  ListPlus,
  ListTree,
  Maximize2,
  MessageSquare,
  Minimize2,
  Minus,
  Network,
  Paintbrush,
  PenLine,
  Pencil,
  Pilcrow,
  Quote,
  RemoveFormatting,
  Scissors,
  Search,
  Sigma,
  Sparkles,
  SquareDashed,
  Strikethrough,
  Superscript,
  Table2,
  Type,
  Underline,
  Upload,
} from 'lucide-react'
import type { HeadingSectionInfo, LinkRangeInfo } from '../cm/brackets-and-commands'
import type {
  EditorBlockAction,
  EditorContextMenuContext,
  EditorContextMenuExtras,
  EditorFormatType,
} from '../model/types'

export type ContextSubmenuKey = 'ai' | 'format' | 'paragraph' | 'insert' | null

export interface EditorContextMenuSnapshot {
  x: number
  y: number
  readOnly: boolean
  hasSelection: boolean
  selectedText: string
  activeFormats: string[]
  activeBlockKind: EditorBlockAction
  linkInfo: LinkRangeInfo | null
  headingInfo: HeadingSectionInfo | null
  isHeadingFolded?: boolean
  sectionText: string | null
  blockId: string | null
  cursorRect: DOMRect
}

interface EditorContextMenuProps {
  snapshot: EditorContextMenuSnapshot | null
  extras?: EditorContextMenuExtras
  enableSearch: boolean
  onClose: () => void
  onFormat: (type: EditorFormatType) => void
  onApplyLink: (href: string) => void
  onOpenLink: (href: string) => void
  onCopyLink: (href: string) => void
  onInsertInternalLink: (ctx: EditorContextMenuContext) => void
  onFindText: (query: string) => void
  onTransformBlock: (action: EditorBlockAction) => void
  onInsertDate: () => void
  onClipboardCut: () => void
  onClipboardCopy: () => void
  onClipboardPaste: (plainText: boolean) => void
  onSelectAll: () => void
  onRenameHeading: (info: HeadingSectionInfo) => void
  onCopySection: (info: HeadingSectionInfo) => void
  onSelectSection: (info: HeadingSectionInfo) => void
  onToggleFoldSection?: (info: HeadingSectionInfo) => void
}

interface SubmenuItemDef {
  id: string
  label: string
  icon: ReactNode
  shortcut?: string
  checked?: boolean
  disabled?: boolean
  onSelect: () => void
  dividerBefore?: boolean
}

function clampPosition(
  rawX: number,
  rawY: number,
  width: number,
  height: number
): { left: number; top: number } {
  if (typeof window === 'undefined') return { left: rawX, top: rawY }
  const margin = 8
  const maxLeft = Math.max(margin, window.innerWidth - width - margin)
  const maxTop = Math.max(margin, window.innerHeight - height - margin)
  return {
    left: Math.min(Math.max(margin, rawX), maxLeft),
    top: Math.min(Math.max(margin, rawY), maxTop),
  }
}

export function EditorContextMenu(props: EditorContextMenuProps) {
  if (!props.snapshot || typeof document === 'undefined') return null
  return (
    <EditorContextMenuInner
      key={`${props.snapshot.x}:${props.snapshot.y}:${props.snapshot.hasSelection}`}
      {...props}
      snapshot={props.snapshot}
    />
  )
}

function EditorContextMenuInner({
  snapshot,
  extras,
  enableSearch,
  onClose,
  onFormat,
  onApplyLink,
  onOpenLink,
  onCopyLink,
  onInsertInternalLink,
  onFindText,
  onTransformBlock,
  onInsertDate,
  onClipboardCut,
  onClipboardCopy,
  onClipboardPaste,
  onSelectAll,
  onRenameHeading,
  onCopySection,
  onSelectSection,
  onToggleFoldSection,
}: Omit<EditorContextMenuProps, 'snapshot'> & { snapshot: EditorContextMenuSnapshot }) {
  const { t } = useTranslation()
  const menuRef = useRef<HTMLDivElement>(null)
  const submenuRef = useRef<HTMLDivElement>(null)
  const [openSubmenu, setOpenSubmenu] = useState<ContextSubmenuKey>(null)
  const [submenuAnchorRect, setSubmenuAnchorRect] = useState<DOMRect | null>(null)
  const [linkFormOpen, setLinkFormOpen] = useState(false)
  const [linkUrlInput, setLinkUrlInput] = useState(snapshot.linkInfo?.href || 'https://')

  const initialMenuPos = clampPosition(snapshot.x, snapshot.y, 250, 360)

  useLayoutEffect(() => {
    const el = menuRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const pos = clampPosition(
      snapshot.x,
      snapshot.y,
      rect.width || 240,
      rect.height || 340
    )
    el.style.left = `${pos.left}px`
    el.style.top = `${pos.top}px`
  }, [snapshot, linkFormOpen])

  useLayoutEffect(() => {
    const el = submenuRef.current
    if (!openSubmenu || !submenuAnchorRect || !el || typeof window === 'undefined') {
      return
    }
    const subRect = el.getBoundingClientRect()
    const width = subRect.width || 224
    const height = subRect.height || 260
    const fitsRight = submenuAnchorRect.right + width + 10 <= window.innerWidth
    const rawX = fitsRight ? submenuAnchorRect.right + 4 : submenuAnchorRect.left - width - 4
    const pos = clampPosition(rawX, submenuAnchorRect.top - 4, width, height)
    el.style.left = `${pos.left}px`
    el.style.top = `${pos.top}px`
  }, [openSubmenu, submenuAnchorRect])

  useEffect(() => {
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null
      if (
        target &&
        (menuRef.current?.contains(target) || submenuRef.current?.contains(target))
      ) {
        return
      }
      onClose()
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        onClose()
      }
    }
    const handleBlur = () => onClose()
    window.addEventListener('pointerdown', handlePointerDown, true)
    window.addEventListener('keydown', handleKeyDown, true)
    window.addEventListener('blur', handleBlur)
    return () => {
      window.removeEventListener('pointerdown', handlePointerDown, true)
      window.removeEventListener('keydown', handleKeyDown, true)
      window.removeEventListener('blur', handleBlur)
    }
  }, [onClose])

  const ctxPayload: EditorContextMenuContext = {
    blockId: snapshot.blockId,
    hasSelection: snapshot.hasSelection,
    selectedText: snapshot.selectedText,
    headingTitle: snapshot.headingInfo?.title ?? null,
    sectionText: snapshot.sectionText,
    cursorRect: snapshot.cursorRect,
  }

  const trimmedSelection = snapshot.selectedText.trim()
  const singleLineSelection = trimmedSelection && !trimmedSelection.includes('\n')
  const findPreview =
    trimmedSelection.length > 20 ? `${trimmedSelection.slice(0, 20)}…` : trimmedSelection

  const activateSubmenu = (key: ContextSubmenuKey, el: HTMLElement | null) => {
    setOpenSubmenu(key)
    setSubmenuAnchorRect(el ? el.getBoundingClientRect() : null)
  }

  const formatItems: SubmenuItemDef[] = [
    {
      id: 'fmt-strong',
      label: t('Bold'),
      icon: <Bold size={15} />,
      shortcut: 'Ctrl+B',
      checked: snapshot.activeFormats.includes('strong'),
      onSelect: () => {
        onFormat('strong')
        onClose()
      },
    },
    {
      id: 'fmt-em',
      label: t('Italic'),
      icon: <Italic size={15} />,
      shortcut: 'Ctrl+I',
      checked: snapshot.activeFormats.includes('em'),
      onSelect: () => {
        onFormat('em')
        onClose()
      },
    },
    {
      id: 'fmt-u',
      label: t('Underline'),
      icon: <Underline size={15} />,
      shortcut: 'Ctrl+U',
      checked: snapshot.activeFormats.includes('u'),
      onSelect: () => {
        onFormat('u')
        onClose()
      },
    },
    {
      id: 'fmt-del',
      label: t('Strikethrough'),
      icon: <Strikethrough size={15} />,
      shortcut: 'Ctrl+Shift+S',
      checked: snapshot.activeFormats.includes('del'),
      onSelect: () => {
        onFormat('del')
        onClose()
      },
    },
    {
      id: 'fmt-mark',
      label: t('Highlight'),
      icon: <Highlighter size={15} />,
      shortcut: 'Ctrl+Shift+H',
      checked: snapshot.activeFormats.includes('mark'),
      onSelect: () => {
        onFormat('mark')
        onClose()
      },
    },
    {
      id: 'fmt-code',
      label: t('Inline Code'),
      icon: <Code size={15} />,
      shortcut: 'Ctrl+`',
      checked: snapshot.activeFormats.includes('inline_code'),
      onSelect: () => {
        onFormat('inline_code')
        onClose()
      },
    },
    {
      id: 'fmt-math',
      label: t('Inline formula'),
      icon: <Sigma size={15} />,
      checked: snapshot.activeFormats.includes('inline_math'),
      onSelect: () => {
        onFormat('inline_math')
        onClose()
      },
    },
    {
      id: 'fmt-clear',
      label: t('Clear formatting'),
      icon: <RemoveFormatting size={15} />,
      dividerBefore: true,
      onSelect: () => {
        onFormat('clear')
        onClose()
      },
    },
  ]

  const paragraphItems: SubmenuItemDef[] = [
    {
      id: 'para-bullet',
      label: t('Bullet List'),
      icon: <List size={15} />,
      checked: snapshot.activeBlockKind === 'bullet-list',
      onSelect: () => {
        onTransformBlock('bullet-list')
        onClose()
      },
    },
    {
      id: 'para-order',
      label: t('Numbered List'),
      icon: <ListOrdered size={15} />,
      checked: snapshot.activeBlockKind === 'order-list',
      onSelect: () => {
        onTransformBlock('order-list')
        onClose()
      },
    },
    {
      id: 'para-task',
      label: t('Task List'),
      icon: <CheckSquare size={15} />,
      shortcut: 'Ctrl+L',
      checked: snapshot.activeBlockKind === 'task-list',
      onSelect: () => {
        onTransformBlock('task-list')
        onClose()
      },
    },
    {
      id: 'para-h1',
      label: t('Heading 1'),
      icon: <Heading1 size={15} />,
      shortcut: 'Ctrl+1',
      checked: snapshot.activeBlockKind === 'heading-1',
      dividerBefore: true,
      onSelect: () => {
        onTransformBlock('heading-1')
        onClose()
      },
    },
    {
      id: 'para-h2',
      label: t('Heading 2'),
      icon: <Heading2 size={15} />,
      shortcut: 'Ctrl+2',
      checked: snapshot.activeBlockKind === 'heading-2',
      onSelect: () => {
        onTransformBlock('heading-2')
        onClose()
      },
    },
    {
      id: 'para-h3',
      label: t('Heading 3'),
      icon: <Heading3 size={15} />,
      shortcut: 'Ctrl+3',
      checked: snapshot.activeBlockKind === 'heading-3',
      onSelect: () => {
        onTransformBlock('heading-3')
        onClose()
      },
    },
    {
      id: 'para-h4',
      label: t('Heading 4'),
      icon: <Heading4 size={15} />,
      shortcut: 'Ctrl+4',
      checked: snapshot.activeBlockKind === 'heading-4',
      onSelect: () => {
        onTransformBlock('heading-4')
        onClose()
      },
    },
    {
      id: 'para-h5',
      label: t('Heading 5'),
      icon: <Heading5 size={15} />,
      shortcut: 'Ctrl+5',
      checked: snapshot.activeBlockKind === 'heading-5',
      onSelect: () => {
        onTransformBlock('heading-5')
        onClose()
      },
    },
    {
      id: 'para-h6',
      label: t('Heading 6'),
      icon: <Heading6 size={15} />,
      shortcut: 'Ctrl+6',
      checked: snapshot.activeBlockKind === 'heading-6',
      onSelect: () => {
        onTransformBlock('heading-6')
        onClose()
      },
    },
    {
      id: 'para-body',
      label: t('Paragraph'),
      icon: <Type size={15} />,
      shortcut: 'Ctrl+0',
      checked: snapshot.activeBlockKind === 'paragraph',
      onSelect: () => {
        onTransformBlock('paragraph')
        onClose()
      },
    },
    {
      id: 'para-quote',
      label: t('Blockquote'),
      icon: <Quote size={15} />,
      checked: snapshot.activeBlockKind === 'block-quote',
      dividerBefore: true,
      onSelect: () => {
        onTransformBlock('block-quote')
        onClose()
      },
    },
    {
      id: 'para-callout',
      label: t('Callout'),
      icon: <Info size={15} />,
      checked: snapshot.activeBlockKind === 'callout',
      onSelect: () => {
        onTransformBlock('callout')
        onClose()
      },
    },
  ]

  const insertItems: SubmenuItemDef[] = [
    {
      id: 'ins-footnote',
      label: t('Footnote'),
      icon: <Superscript size={15} />,
      onSelect: () => {
        onTransformBlock('footnote')
        onClose()
      },
    },
    {
      id: 'ins-table',
      label: t('Table'),
      icon: <Table2 size={15} />,
      onSelect: () => {
        onTransformBlock('table')
        onClose()
      },
    },
    {
      id: 'ins-callout',
      label: t('Callout'),
      icon: <Info size={15} />,
      onSelect: () => {
        onTransformBlock('callout')
        onClose()
      },
    },
    {
      id: 'ins-hr',
      label: t('Horizontal Rule'),
      icon: <Minus size={15} />,
      onSelect: () => {
        onTransformBlock('thematic-break')
        onClose()
      },
    },
    {
      id: 'ins-code',
      label: t('Code Block'),
      icon: <Code size={15} />,
      onSelect: () => {
        onTransformBlock('code-block')
        onClose()
      },
    },
    {
      id: 'ins-math',
      label: t('Math formula'),
      icon: <Sigma size={15} />,
      onSelect: () => {
        onTransformBlock('math-block')
        onClose()
      },
    },
    {
      id: 'ins-mermaid',
      label: t('Mermaid Diagram'),
      icon: <Network size={15} />,
      onSelect: () => {
        onTransformBlock('mermaid')
        onClose()
      },
    },
    {
      id: 'ins-date',
      label: t('Date'),
      icon: <CalendarDays size={15} />,
      onSelect: () => {
        onInsertDate()
        onClose()
      },
    },
  ]

  if (extras?.onInsertSource) {
    insertItems.push({
      id: 'ins-source',
      label: t('Reference a source'),
      icon: <BookOpen size={15} />,
      dividerBefore: true,
      onSelect: () => {
        onClose()
        extras.onInsertSource?.(ctxPayload)
      },
    })
  }
  if (extras?.onInsertFavorite) {
    insertItems.push({
      id: 'ins-favorite',
      label: t('Insert favorite'),
      icon: <Bookmark size={15} />,
      onSelect: () => {
        onClose()
        extras.onInsertFavorite?.(ctxPayload)
      },
    })
  }
  if (extras?.onUploadMedia) {
    insertItems.push({
      id: 'ins-upload',
      label: t('Upload media'),
      icon: <Upload size={15} />,
      onSelect: () => {
        onClose()
        extras.onUploadMedia?.(ctxPayload)
      },
    })
  }
  if (extras?.onInsertRichBlock) {
    insertItems.push(
      {
        id: 'ins-toc',
        label: t('Table of contents'),
        icon: <ListTree size={15} />,
        dividerBefore: true,
        onSelect: () => {
          onClose()
          extras.onInsertRichBlock?.('tableOfContents', ctxPayload)
        },
      },
      {
        id: 'ins-task-table',
        label: t('Task table'),
        icon: <Table2 size={15} />,
        onSelect: () => {
          onClose()
          extras.onInsertRichBlock?.('taskTable', ctxPayload)
        },
      },
      {
        id: 'ins-quiz',
        label: t('Quiz'),
        icon: <Sparkles size={15} />,
        onSelect: () => {
          onClose()
          extras.onInsertRichBlock?.('quiz', ctxPayload)
        },
      },
      {
        id: 'ins-flashcards',
        label: t('Flashcards'),
        icon: <FileText size={15} />,
        onSelect: () => {
          onClose()
          extras.onInsertRichBlock?.('flashcards', ctxPayload)
        },
      }
    )
  }

  const aiItems: SubmenuItemDef[] = extras?.onAskAI
    ? [
        {
          id: 'ai-ask',
          label: t('Ask about this…'),
          icon: <Sparkles size={15} />,
          onSelect: () => {
            onClose()
            extras.onAskAI?.(ctxPayload)
          },
        },
        {
          id: 'ai-rewrite',
          label: t('Rewrite'),
          icon: <PenLine size={15} />,
          dividerBefore: true,
          onSelect: () => {
            onClose()
            extras.onAskAI?.(
              ctxPayload,
              t('Rewrite the selected text; preserve the rest of the block')
            )
          },
        },
        {
          id: 'ai-shorter',
          label: t('Make shorter'),
          icon: <Minimize2 size={15} />,
          onSelect: () => {
            onClose()
            extras.onAskAI?.(ctxPayload, t('Shorten the selected text'))
          },
        },
        {
          id: 'ai-longer',
          label: t('Make longer'),
          icon: <Maximize2 size={15} />,
          onSelect: () => {
            onClose()
            extras.onAskAI?.(ctxPayload, t('Expand the selected text'))
          },
        },
        {
          id: 'ai-translate',
          label: t('Translate'),
          icon: <Languages size={15} />,
          onSelect: () => {
            onClose()
            extras.onAskAI?.(ctxPayload, t('Translate the selected text'))
          },
        },
        {
          id: 'ai-explain',
          label: t('Explain in a comment'),
          icon: <MessageSquare size={15} />,
          onSelect: () => {
            onClose()
            extras.onAskAI?.(ctxPayload, t('Explain this passage in a comment'))
          },
        },
      ]
    : []

  const activeSubmenuItems: Record<Exclude<ContextSubmenuKey, null>, SubmenuItemDef[]> = {
    ai: aiItems,
    format: formatItems,
    paragraph: paragraphItems,
    insert: insertItems,
  }

  return createPortal(
    <>
      <div
        ref={menuRef}
        className="dt-editor-ctxmenu"
        role="menu"
        aria-label={t('Editor context menu')}
        style={{ left: `${initialMenuPos.left}px`, top: `${initialMenuPos.top}px` }}
        onMouseDown={e => {
          if (!(e.target as HTMLElement).closest('input')) {
            e.preventDefault()
          }
        }}
      >
        {snapshot.linkInfo && (
          <>
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => {
                onOpenLink(snapshot.linkInfo!.href)
                onClose()
              }}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <ExternalLink size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Open link')}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => {
                onCopyLink(snapshot.linkInfo!.href)
                onClose()
              }}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <Copy size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Copy link URL')}</span>
            </button>
            <div className="dt-editor-ctxmenu-divider" />
          </>
        )}

        {!snapshot.readOnly && (
          <>
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => {
                onInsertInternalLink(ctxPayload)
                onClose()
              }}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <Link2 size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Add internal link')}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => setLinkFormOpen(prev => !prev)}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <ExternalLink size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Add external link')}</span>
            </button>
            {linkFormOpen && (
              <form
                className="dt-editor-ctxmenu-link-form"
                onSubmit={e => {
                  e.preventDefault()
                  const trimmed = linkUrlInput.trim()
                  if (!trimmed) return
                  onApplyLink(trimmed)
                  onClose()
                }}
              >
                <input
                  autoFocus
                  type="text"
                  aria-label={t('Link URL')}
                  placeholder={t('Paste a link…')}
                  value={linkUrlInput}
                  onChange={e => setLinkUrlInput(e.target.value)}
                />
                <div className="dt-editor-ctxmenu-link-actions">
                  <button type="button" onClick={() => setLinkFormOpen(false)}>
                    {t('Cancel')}
                  </button>
                  <button type="submit">{t('Apply')}</button>
                </div>
              </form>
            )}
            <div className="dt-editor-ctxmenu-divider" />
          </>
        )}

        {(singleLineSelection && enableSearch) || (!snapshot.readOnly && aiItems.length > 0) ? (
          <>
            {singleLineSelection && enableSearch && (
              <button
                type="button"
                role="menuitem"
                className="dt-editor-ctxmenu-item"
                onMouseEnter={() => setOpenSubmenu(null)}
                onClick={() => {
                  onFindText(trimmedSelection)
                  onClose()
                }}
              >
                <span className="dt-editor-ctxmenu-item-icon">
                  <Search size={15} />
                </span>
                <span className="dt-editor-ctxmenu-item-label">
                  {t('Find "{{text}}"', { text: findPreview })}
                </span>
              </button>
            )}
            {!snapshot.readOnly && aiItems.length > 0 && (
              <button
                type="button"
                role="menuitem"
                aria-haspopup="menu"
                aria-expanded={openSubmenu === 'ai'}
                className={`dt-editor-ctxmenu-item ${openSubmenu === 'ai' ? 'is-active' : ''}`}
                onMouseEnter={e => activateSubmenu('ai', e.currentTarget)}
                onClick={e => activateSubmenu('ai', e.currentTarget)}
              >
                <span className="dt-editor-ctxmenu-item-icon">
                  <Sparkles size={15} />
                </span>
                <span className="dt-editor-ctxmenu-item-label">{t('Ask Dito')}</span>
                <span className="dt-editor-ctxmenu-item-end">
                  <ChevronRight size={14} />
                </span>
              </button>
            )}
            <div className="dt-editor-ctxmenu-divider" />
          </>
        ) : null}

        {!snapshot.readOnly && (
          <>
            <button
              type="button"
              role="menuitem"
              aria-haspopup="menu"
              aria-expanded={openSubmenu === 'format'}
              className={`dt-editor-ctxmenu-item ${openSubmenu === 'format' ? 'is-active' : ''}`}
              onMouseEnter={e => activateSubmenu('format', e.currentTarget)}
              onClick={e => activateSubmenu('format', e.currentTarget)}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <Paintbrush size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Format')}</span>
              <span className="dt-editor-ctxmenu-item-end">
                <ChevronRight size={14} />
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              aria-haspopup="menu"
              aria-expanded={openSubmenu === 'paragraph'}
              className={`dt-editor-ctxmenu-item ${openSubmenu === 'paragraph' ? 'is-active' : ''}`}
              onMouseEnter={e => activateSubmenu('paragraph', e.currentTarget)}
              onClick={e => activateSubmenu('paragraph', e.currentTarget)}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <Pilcrow size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Paragraph settings')}</span>
              <span className="dt-editor-ctxmenu-item-end">
                <ChevronRight size={14} />
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              aria-haspopup="menu"
              aria-expanded={openSubmenu === 'insert'}
              className={`dt-editor-ctxmenu-item ${openSubmenu === 'insert' ? 'is-active' : ''}`}
              onMouseEnter={e => activateSubmenu('insert', e.currentTarget)}
              onClick={e => activateSubmenu('insert', e.currentTarget)}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <ListPlus size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Insert')}</span>
              <span className="dt-editor-ctxmenu-item-end">
                <ChevronRight size={14} />
              </span>
            </button>
            <div className="dt-editor-ctxmenu-divider" />
          </>
        )}

        {!snapshot.readOnly && (
          <button
            type="button"
            role="menuitem"
            className="dt-editor-ctxmenu-item"
            disabled={!snapshot.hasSelection}
            onMouseEnter={() => setOpenSubmenu(null)}
            onClick={() => {
              onClipboardCut()
              onClose()
            }}
          >
            <span className="dt-editor-ctxmenu-item-icon">
              <Scissors size={15} />
            </span>
            <span className="dt-editor-ctxmenu-item-label">{t('Cut')}</span>
            <span className="dt-editor-ctxmenu-item-end">
              <span className="dt-editor-ctxmenu-shortcut">{'Ctrl+X'}</span>
            </span>
          </button>
        )}
        <button
          type="button"
          role="menuitem"
          className="dt-editor-ctxmenu-item"
          onMouseEnter={() => setOpenSubmenu(null)}
          onClick={() => {
            onClipboardCopy()
            onClose()
          }}
        >
          <span className="dt-editor-ctxmenu-item-icon">
            <Copy size={15} />
          </span>
          <span className="dt-editor-ctxmenu-item-label">{t('Copy')}</span>
          <span className="dt-editor-ctxmenu-item-end">
            <span className="dt-editor-ctxmenu-shortcut">{'Ctrl+C'}</span>
          </span>
        </button>
        {!snapshot.readOnly && (
          <>
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => {
                onClipboardPaste(false)
                onClose()
              }}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <ClipboardPaste size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Paste')}</span>
              <span className="dt-editor-ctxmenu-item-end">
                <span className="dt-editor-ctxmenu-shortcut">{'Ctrl+V'}</span>
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => {
                onClipboardPaste(true)
                onClose()
              }}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <ClipboardType size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Paste as plain text')}</span>
            </button>
          </>
        )}
        <button
          type="button"
          role="menuitem"
          className="dt-editor-ctxmenu-item"
          onMouseEnter={() => setOpenSubmenu(null)}
          onClick={() => {
            onSelectAll()
            onClose()
          }}
        >
          <span className="dt-editor-ctxmenu-item-icon">
            <SquareDashed size={15} />
          </span>
          <span className="dt-editor-ctxmenu-item-label">{t('Select all')}</span>
          <span className="dt-editor-ctxmenu-item-end">
            <span className="dt-editor-ctxmenu-shortcut">{'Ctrl+A'}</span>
          </span>
        </button>

        {snapshot.headingInfo && (
          <>
            <div className="dt-editor-ctxmenu-divider" />
            {onToggleFoldSection &&
              snapshot.headingInfo.sectionTo > snapshot.headingInfo.lineTo && (
                <button
                  type="button"
                  role="menuitem"
                  className="dt-editor-ctxmenu-item"
                  onMouseEnter={() => setOpenSubmenu(null)}
                  onClick={() => {
                    onToggleFoldSection(snapshot.headingInfo!)
                    onClose()
                  }}
                >
                  <span className="dt-editor-ctxmenu-item-icon">
                    {snapshot.isHeadingFolded ? (
                      <ChevronRight size={15} />
                    ) : (
                      <ChevronDown size={15} />
                    )}
                  </span>
                  <span className="dt-editor-ctxmenu-item-label">
                    {t(snapshot.isHeadingFolded ? 'Unfold section' : 'Fold section')}
                  </span>
                </button>
              )}
            {!snapshot.readOnly && (
              <button
                type="button"
                role="menuitem"
                className="dt-editor-ctxmenu-item"
                onMouseEnter={() => setOpenSubmenu(null)}
                onClick={() => {
                  onRenameHeading(snapshot.headingInfo!)
                  onClose()
                }}
              >
                <span className="dt-editor-ctxmenu-item-icon">
                  <Pencil size={15} />
                </span>
                <span className="dt-editor-ctxmenu-item-label">{t('Rename heading')}</span>
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => {
                onCopySection(snapshot.headingInfo!)
                onClose()
              }}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <Copy size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Copy section')}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="dt-editor-ctxmenu-item"
              onMouseEnter={() => setOpenSubmenu(null)}
              onClick={() => {
                onSelectSection(snapshot.headingInfo!)
                onClose()
              }}
            >
              <span className="dt-editor-ctxmenu-item-icon">
                <SquareDashed size={15} />
              </span>
              <span className="dt-editor-ctxmenu-item-label">{t('Select section')}</span>
            </button>
            {!snapshot.readOnly && extras?.onAskAI && (
              <button
                type="button"
                role="menuitem"
                className="dt-editor-ctxmenu-item"
                onMouseEnter={() => setOpenSubmenu(null)}
                onClick={() => {
                  onClose()
                  extras.onAskAI?.({
                    ...ctxPayload,
                    headingTitle: snapshot.headingInfo!.title,
                  })
                }}
              >
                <span className="dt-editor-ctxmenu-item-icon">
                  <Sparkles size={15} />
                </span>
                <span className="dt-editor-ctxmenu-item-label">{t('Ask Dito about section')}</span>
              </button>
            )}
          </>
        )}
      </div>

      {openSubmenu && activeSubmenuItems[openSubmenu].length > 0 && (
        <div
          ref={submenuRef}
          className="dt-editor-ctxmenu-submenu"
          role="menu"
          style={{
            left: `${(submenuAnchorRect?.right ?? initialMenuPos.left + 220) + 4}px`,
            top: `${(submenuAnchorRect?.top ?? initialMenuPos.top) - 4}px`,
          }}
          onMouseDown={e => e.preventDefault()}
        >
          {activeSubmenuItems[openSubmenu].map(item => (
            <div key={item.id}>
              {item.dividerBefore && <div className="dt-editor-ctxmenu-divider" />}
              <button
                type="button"
                role="menuitem"
                className="dt-editor-ctxmenu-item"
                disabled={item.disabled}
                onClick={item.onSelect}
              >
                <span className="dt-editor-ctxmenu-item-icon">{item.icon}</span>
                <span className="dt-editor-ctxmenu-item-label">{item.label}</span>
                <span className="dt-editor-ctxmenu-item-end">
                  {item.shortcut && (
                    <span className="dt-editor-ctxmenu-shortcut">{item.shortcut}</span>
                  )}
                  {item.checked && <Check size={14} />}
                </span>
              </button>
            </div>
          ))}
        </div>
      )}
    </>,
    document.body
  )
}
