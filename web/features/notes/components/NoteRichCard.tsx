'use client'

import dynamic from 'next/dynamic'
import { useState } from 'react'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ArrowUpRight,
  ChevronRight,
  ExternalLink,
  FileCode,
  FileText,
  FileUp,
  Globe,
  Info,
  Lightbulb,
  ListTree,
  LoaderCircle,
  Pencil,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import Tooltip from '@/shared/ui/Tooltip'
import { apiUrl } from '@/lib/api'
import type { NoteBlock } from '@/lib/notes-api'
import { findNoteBlockElement } from '../model/block-dom'
import { blockPreview } from '../model/blocks'
import {
  markTextMarkdownToNoteBlocks,
  noteBlocksToMarkTextMarkdown,
  parseInlineMarkTextMarkdown,
} from '@/features/marktext/model/document-bridge'
import { inlineText } from '../model/threads'
import { safeNoteUrl } from '../model/urls'
import { activeNoteUploads } from './NoteUpload'

const Learning = dynamic(() => import('./NoteLearningContent'), { ssr: false })
const FavoriteBlock = dynamic(() => import('./NoteFavoriteBlock'), { ssr: false })
const TaskView = dynamic(() => import('./NoteTaskView'), { ssr: false })
const Markdown = dynamic(() => import('@/components/common/MarkdownRenderer'), { ssr: false })

const CALLOUT_ICONS = {
  tip: Lightbulb,
  info: Info,
  warning: AlertTriangle,
} as const

function WebCardBody({
  block,
  readOnly,
  onUpdate,
}: {
  block: NoteBlock
  readOnly: boolean
  onUpdate: (patch: Partial<NoteBlock>) => void
}) {
  const { t } = useTranslation()
  const props = block.props || {}
  const currentUrl = String(props.url || '')
  const [edit, setEdit] = useState(!currentUrl && !readOnly)
  const [url, setUrl] = useState(currentUrl)
  const [mode, setMode] = useState(String(props.mode || 'bookmark'))

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    const clean = safeNoteUrl(url.trim())
    if (!clean) return
    onUpdate({
      props: {
        ...props,
        url: clean,
        mode,
        title: String(props.title || '') || new URL(clean).hostname,
      },
    })
    setEdit(false)
  }

  const safe = safeNoteUrl(currentUrl)
  let host = currentUrl
  if (safe) {
    try {
      host = new URL(safe).hostname
    } catch {
      /* keep raw url */
    }
  }

  return (
    <div className="dt-note-web-card">
      {edit && !readOnly ? (
        <form onSubmit={save}>
          <input
            type="url"
            value={url}
            onChange={e => setUrl(e.target.value)}
            placeholder={t('https://')}
            autoFocus
            aria-label={t('Link URL')}
          />
          <select value={mode} onChange={e => setMode(e.target.value)} aria-label={t('Bookmark')}>
            <option value="bookmark">{t('Bookmark')}</option>
            <option value="embed">{t('Embed')}</option>
          </select>
          <div className="dt-note-form-actions">
            {currentUrl && (
              <button className="dt-note-action" type="button" onClick={() => setEdit(false)}>
                {t('Cancel')}
              </button>
            )}
            <button className="dt-note-action is-primary" type="submit">
              {t('Save')}
            </button>
          </div>
        </form>
      ) : (
        <>
          <div className="dt-note-web-card-header">
            <Globe size={22} />
            <a href={safe || undefined} target="_blank" rel="noopener noreferrer">
              <strong>{String(props.title || host)}</strong>
              <span>{String(props.description || currentUrl)}</span>
              <small>
                {host} <ExternalLink size={11} />
              </small>
            </a>
            {!readOnly && (
              <button type="button" aria-label={t('Edit link')} onClick={() => setEdit(true)}>
                <Pencil size={14} />
              </button>
            )}
          </div>
          {props.mode === 'embed' && safe && (
            <>
              <iframe
                title={String(props.title || host)}
                src={safe}
                sandbox="allow-scripts allow-presentation"
                referrerPolicy="no-referrer"
                loading="lazy"
              />
              <p className="dt-note-hint">
                {t('If the site blocks embedding, open the link above')}
              </p>
            </>
          )}
        </>
      )}
    </div>
  )
}

function HtmlEmbedBody({
  block,
  readOnly,
  onUpdate,
}: {
  block: NoteBlock
  readOnly: boolean
  onUpdate: (patch: Partial<NoteBlock>) => void
}) {
  const { t } = useTranslation()
  const props = block.props || {}
  const source = String(props.source || '')
  const [editing, setEditing] = useState(!source && !readOnly)

  return (
    <div className="dt-note-html">
      <div className="dt-note-block-label">
        <FileCode size={14} aria-hidden />
        <span>{t('HTML')}</span>
        {!readOnly && (
          <span className="dt-note-segment" role="group" aria-label={t('HTML')}>
            <button type="button" aria-pressed={editing} onClick={() => setEditing(true)}>
              {t('Edit')}
            </button>
            <button
              type="button"
              aria-pressed={!editing}
              disabled={!source.trim()}
              onClick={() => setEditing(false)}
            >
              {t('Preview')}
            </button>
          </span>
        )}
      </div>
      {editing && !readOnly ? (
        <textarea
          aria-label={t('HTML source')}
          value={source}
          onChange={e => onUpdate({ props: { ...props, source: e.target.value } })}
          spellCheck={false}
          placeholder={t('<h2>...</h2>')}
        />
      ) : (
        <iframe
          title={t('HTML preview')}
          sandbox=""
          srcDoc={`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src https: data:; style-src 'unsafe-inline';"><style>body{font:15px system-ui;line-height:1.6;padding:16px;overflow-wrap:anywhere}</style>${source}`}
        />
      )}
    </div>
  )
}

function ToggleHeadingBody({
  block,
  readOnly,
  onUpdate,
}: {
  block: NoteBlock
  readOnly: boolean
  onUpdate: (patch: Partial<NoteBlock>) => void
}) {
  const { t } = useTranslation()
  const props = block.props || {}
  const open = !props.collapsed
  const titleText = inlineText(block.content)
  const childrenMarkdown = noteBlocksToMarkTextMarkdown(block.children || [])

  return (
    <div className="dt-note-toggle" data-collapsed={!open}>
      <div className="dt-note-toggle-row">
        <button
          type="button"
          className="dt-note-toggle-arrow"
          aria-expanded={open}
          aria-label={t(open ? 'Collapse' : 'Expand')}
          onClick={() => onUpdate({ props: { ...props, collapsed: open } })}
        >
          <ChevronRight size={18} />
        </button>
        {readOnly ? (
          <span className="font-semibold">{titleText}</span>
        ) : (
          <input
            type="text"
            className="w-full bg-transparent text-base font-semibold outline-none"
            value={titleText}
            placeholder={t('Untitled')}
            onChange={e => onUpdate({ content: parseInlineMarkTextMarkdown(e.target.value) })}
          />
        )}
      </div>
      {open && (
        <div className="dt-note-toggle-body mt-2 space-y-2 pl-6">
          {readOnly ? (
            childrenMarkdown && <Markdown content={childrenMarkdown} />
          ) : (
            <textarea
              className="min-h-[56px] w-full resize-y rounded-lg border border-border/70 bg-transparent px-3 py-2 text-sm outline-none focus:border-primary/60"
              value={childrenMarkdown}
              placeholder=""
              onChange={e =>
                onUpdate({
                  children: markTextMarkdownToNoteBlocks(e.target.value, block.children),
                })
              }
            />
          )}
        </div>
      )}
    </div>
  )
}

function CalloutBody({
  block,
  readOnly,
  onUpdate,
}: {
  block: NoteBlock
  readOnly: boolean
  onUpdate: (patch: Partial<NoteBlock>) => void
}) {
  const { t } = useTranslation()
  const props = block.props || {}
  const tone = (String(props.tone || 'tip') as keyof typeof CALLOUT_ICONS) || 'tip'
  const Icon = CALLOUT_ICONS[tone] || Info
  const text = inlineText(block.content)

  return (
    <div className="dt-note-callout" data-tone={tone}>
      <button
        type="button"
        disabled={readOnly}
        aria-label={t('Change callout style')}
        onClick={() => {
          const tones = Object.keys(CALLOUT_ICONS)
          const next = tones[(tones.indexOf(tone) + 1) % tones.length]
          onUpdate({ props: { ...props, tone: next } })
        }}
      >
        <Icon size={20} />
      </button>
      {readOnly ? (
        <div className="dt-note-callout-text">
          <Markdown content={text} />
        </div>
      ) : (
        <textarea
          className="dt-note-callout-text w-full resize-none bg-transparent outline-none"
          rows={Math.max(1, text.split('\n').length)}
          value={text}
          placeholder=""
          onChange={e => onUpdate({ content: parseInlineMarkTextMarkdown(e.target.value) })}
        />
      )}
    </div>
  )
}

export default function NoteRichCard({
  block,
  allBlocks,
  readOnly = false,
  onUpdate,
  onRemove,
  onMove,
  onAsk,
}: {
  block: NoteBlock
  allBlocks: NoteBlock[]
  readOnly?: boolean
  onUpdate: (blockId: string, updater: (prev: NoteBlock) => NoteBlock) => void
  onRemove: (blockId: string) => void
  onMove: (blockId: string, direction: 'up' | 'down') => void
  onAsk?: (blockId: string, rect: DOMRect) => void
}) {
  const { t } = useTranslation()
  const props = block.props || {}

  const updatePatch = (patch: Partial<NoteBlock>) =>
    onUpdate(block.id, prev => ({ ...prev, ...patch }))

  const renderInner = () => {
    switch (block.type) {
      case 'learning':
        return (
          <Learning
            id={block.id}
            kind={String(props.kind || '')}
            prompt={String(props.prompt || '')}
            markdown={String(props.markdown || '')}
            data={String(props.data || '{}')}
            sourceUrl={String(props.sourceUrl || '')}
            readOnly={readOnly}
            onChange={patch =>
              onUpdate(block.id, prev => ({
                ...prev,
                props: { ...prev.props, ...patch },
              }))
            }
          />
        )

      case 'clip':
        return (
          <FavoriteBlock
            title={String(props.title || '')}
            markdown={String(props.markdown || '')}
            sourceUrl={String(props.sourceUrl || '')}
            type={String(props.favoriteType || props.type || '')}
            summary={String(props.summary || '')}
            metadata={String(props.metadata || '{}')}
            expanded={Boolean(props.expanded)}
            onExpanded={expanded =>
              onUpdate(block.id, prev => ({
                ...prev,
                props: { ...prev.props, expanded },
              }))
            }
          />
        )

      case 'taskView':
        return (
          <div className="dt-note-data-view">
            <TaskView
              view={String(props.view || 'table')}
              onViewChange={view =>
                onUpdate(block.id, prev => ({ ...prev, props: { ...prev.props, view } }))
              }
            />
          </div>
        )

      case 'callout':
        return <CalloutBody block={block} readOnly={readOnly} onUpdate={updatePatch} />

      case 'toggleHeading':
        return <ToggleHeadingBody block={block} readOnly={readOnly} onUpdate={updatePatch} />

      case 'noteColumns': {
        const columns = Array.isArray(block.children) ? block.children : []
        return (
          <div className="dt-note-columns">
            {columns.map(col => {
              const md = noteBlocksToMarkTextMarkdown(col.children || [])
              return (
                <div key={col.id} className="dt-note-column rounded-lg border border-border/60 p-3">
                  {readOnly ? (
                    <Markdown content={md} />
                  ) : (
                    <textarea
                      className="min-h-[84px] w-full resize-y bg-transparent text-sm outline-none"
                      value={md}
                      onChange={e =>
                        onUpdate(block.id, prev => ({
                          ...prev,
                          children: (prev.children || []).map(item =>
                            item.id === col.id
                              ? {
                                  ...item,
                                  children: markTextMarkdownToNoteBlocks(
                                    e.target.value,
                                    item.children
                                  ),
                                }
                              : item
                          ),
                        }))
                      }
                    />
                  )}
                </div>
              )
            })}
          </div>
        )
      }

      case 'tableOfContents': {
        const headings = allBlocks
          .filter(item => item.type === 'heading' || item.type === 'toggleHeading')
          .map(item => ({
            id: item.id,
            level: Number(item.props?.level) || 1,
            text: inlineText(item.content),
          }))
          .filter(item => item.text.trim())
        return (
          <nav className="dt-note-toc" aria-label={t('Table of contents')}>
            <div className="dt-note-block-label">
              <ListTree size={14} aria-hidden />
              <span>{t('Table of contents')}</span>
            </div>
            {headings.length === 0 ? (
              <p className="dt-note-hint">{t('Headings in this page appear here automatically')}</p>
            ) : (
              headings.map(heading => (
                <button
                  key={heading.id}
                  type="button"
                  style={{ paddingLeft: `${(heading.level - 1) * 14}px` }}
                  onClick={() => {
                    const target = findNoteBlockElement(document, heading.id)
                    target?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                  }}
                >
                  {heading.text}
                </button>
              ))
            )}
          </nav>
        )
      }

      case 'webCard':
        return <WebCardBody block={block} readOnly={readOnly} onUpdate={updatePatch} />

      case 'htmlEmbed':
        return <HtmlEmbedBody block={block} readOnly={readOnly} onUpdate={updatePatch} />

      case 'noteUpload': {
        const pending = activeNoteUploads.has(block.id)
        return (
          <div className="dt-note-upload" aria-busy={pending}>
            {pending ? <LoaderCircle size={18} className="animate-spin" /> : <FileUp size={18} />}
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm">{String(props.name || '')}</div>
              <p
                className="text-xs text-[var(--muted-foreground)]"
                role={props.error ? 'alert' : 'status'}
              >
                {pending
                  ? t('Uploading…')
                  : String(props.error || t('Choose the file again to finish uploading.'))}
              </p>
            </div>
            {!pending && !readOnly && (
              <button
                type="button"
                className="dt-note-action"
                onClick={e =>
                  e.currentTarget.dispatchEvent(
                    new CustomEvent('note-upload-retry', {
                      bubbles: true,
                      detail: { blockId: block.id },
                    })
                  )
                }
              >
                {t('Choose file')}
              </button>
            )}
          </div>
        )
      }

      case 'file': {
        const url = safeNoteUrl(props.url)
        return (
          <div className="dt-note-file">
            <a href={url ? apiUrl(url) : undefined} target="_blank" rel="noopener noreferrer">
              <FileText size={20} aria-hidden="true" />
              <span>{String(props.name || props.url || '')}</span>
              <ArrowUpRight size={16} aria-hidden="true" />
            </a>
            {Boolean(props.caption) && <p>{String(props.caption)}</p>}
          </div>
        )
      }

      case 'video': {
        const url = safeNoteUrl(props.url)
        return (
          <div className="dt-note-file">
            {url ? <video controls src={apiUrl(url)} className="max-h-[420px] w-full rounded-lg" /> : null}
            {Boolean(props.caption || props.name) && (
              <p className="mt-1 text-xs text-muted-foreground">{String(props.caption || props.name)}</p>
            )}
          </div>
        )
      }

      case 'audio': {
        const url = safeNoteUrl(props.url)
        return (
          <div className="dt-note-file">
            {url ? <audio controls src={apiUrl(url)} className="w-full" /> : null}
            {Boolean(props.caption || props.name) && (
              <p className="mt-1 text-xs text-muted-foreground">{String(props.caption || props.name)}</p>
            )}
          </div>
        )
      }

      case 'noteDate':
        return <span className="dt-note-date">{String(props.date || '')}</span>

      default:
        return (
          <div className="rounded-lg border border-border/60 p-3 text-sm">
            <Markdown content={blockPreview(block)} />
          </div>
        )
    }
  }

  return (
    <div className="dt-note-rich-card" data-note-block-id={block.id} data-block-type={block.type}>
      {!readOnly && (
        <div className="dt-note-rich-card-bar" aria-label={t('Insert block')}>
          {onAsk && (
            <Tooltip label={t('Ask Dito')}>
              <button
                type="button"
                aria-label={t('Ask Dito')}
                onClick={e => onAsk(block.id, e.currentTarget.getBoundingClientRect())}
              >
                <Sparkles size={13} />
              </button>
            </Tooltip>
          )}
          <Tooltip label={t('Move up')}>
            <button
              type="button"
              aria-label={t('Move up')}
              onClick={() => onMove(block.id, 'up')}
            >
              <ArrowUp size={13} />
            </button>
          </Tooltip>
          <Tooltip label={t('Move down')}>
            <button
              type="button"
              aria-label={t('Move down')}
              onClick={() => onMove(block.id, 'down')}
            >
              <ArrowDown size={13} />
            </button>
          </Tooltip>
          <Tooltip label={t('Delete')}>
            <button
              type="button"
              data-danger="true"
              aria-label={t('Delete')}
              onClick={() => onRemove(block.id)}
            >
              <Trash2 size={13} />
            </button>
          </Tooltip>
        </div>
      )}
      {renderInner()}
    </div>
  )
}
