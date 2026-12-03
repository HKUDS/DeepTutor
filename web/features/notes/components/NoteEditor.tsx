'use client'

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { createPortal } from 'react-dom'
import { useRouter } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import {
  BookOpen,
  Bookmark,
  CalendarDays,
  Check,
  CheckSquare,
  Code,
  Columns2,
  FileCode,
  FileText,
  Film,
  Globe,
  Heading1,
  Heading2,
  Heading3,
  Info,
  Image as ImageIcon,
  List,
  ListOrdered,
  ListTree,
  MessageSquare,
  Minus,
  Music,
  Network,
  Quote,
  Sigma,
  Sparkles,
  Table2,
  Type,
  Upload,
  X,
} from 'lucide-react'
import {
  MarkdownEditor,
  type DeepTutorPortalSlot,
  type EditorBlockAction,
  type MarkdownEditorHandle,
} from '@/features/editor/components/MarkdownEditor'
import {
  markdownToNoteBlocks,
  noteBlocksToMarkdown,
  parseDeepTutorBlockJson,
} from '@/features/editor/model/document-bridge'
import type { FavoriteSnapshot } from '@/lib/favorite-content'
import { apiFetch, apiUrl } from '@/lib/api'
import {
  listNotes,
  type NoteBlock,
  type NotePage,
  type NoteSuggestion,
  type NoteSummary,
} from '@/lib/notes-api'
import { basicPreviewKinds, isBasicPreviewKind, type BlockPreviewKind } from '../model/block-previews'
import { findNoteBlockElement } from '../model/block-dom'
import type { NoteClipInput } from '../model/clip-editing'
import { LEARNING_KINDS } from '../model/learning-kinds'
import { parseNoteMarkdown } from '../model/markdown'
import { noteMediaAccept, noteMediaType } from '../model/media'
import { researchOutline } from '../model/research'
import type { NoteThreadView } from '../model/threads'
import { safeNoteUrl } from '../model/urls'
import NoteInsertMenu, { type NoteMenuItem } from './NoteInsertMenu'
import NoteRichCard from './NoteRichCard'
import NoteSuggestionContent from './NoteSuggestionContent'
import NoteThreadMarkers from './NoteThreadMarkers'
import { activeNoteUploads } from '../model/uploads'
import './notes.css'

const NONE_CONTENT_BLOCK_TYPES = new Set([
  'learning',
  'clip',
  'taskView',
  'tableOfContents',
  'webCard',
  'htmlEmbed',
  'noteUpload',
  'math',
  'divider',
  'image',
  'video',
  'audio',
  'file',
  'noteColumns',
  'noteColumn',
])

const createId = () =>
  typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `note-${Math.random().toString(36).slice(2, 10)}`

/** Drop inline content a block type cannot hold. A stray string there (a model
 *  echoing "timeline" into a learning block) makes the editor reject the page. */
export function fitSchema(blocks: NoteBlock[]): NoteBlock[] {
  return blocks.map(block => {
    const { content, ...rest } = block
    return {
      ...(NONE_CONTENT_BLOCK_TYPES.has(block.type) ? rest : { ...rest, content }),
      children: fitSchema(block.children || []),
    } as NoteBlock
  })
}

/** Reuse the notebook's normal migration before clipping into an unopened legacy page. */
export function parseLegacyNoteContent(markdown: string): NoteBlock[] {
  return parseNoteMarkdown(markdown, text => markdownToNoteBlocks(text))
}

export interface NoteEditorHandle {
  blocks: () => NoteBlock[]
  setEditable: (editable: boolean) => void
  replace: (blocks: NoteBlock[]) => void
  parse: (markdown: string) => NoteBlock[]
  insertClip: (
    title: string,
    markdown: string,
    sourceUrl: string,
    sourceId?: string,
    favorite?: FavoriteSnapshot
  ) => void
  insertClips: (clips: NoteClipInput[]) => void
  focusBlock: (id: string) => void
  /** A learning block of ``kind`` right after ``blockId``; its id, or null. */
  insertLearningAfter: (blockId: string, kind: string, prompt: string) => string | null
  /** Keep the request a learning block is regenerated from as its prompt. */
  updateLearningPrompt: (blockId: string, prompt: string) => void
  /** The block the caret is in, for "ask Dito" from outside the page. */
  cursorBlockId: () => string | null
  hasBlock: (id: string) => boolean
  toggleSourceMode?: (force?: boolean) => void
  openSearch?: () => void
}

/** Where a conversation is opened from, and what it starts with. */
export interface NoteAsk {
  blockId: string
  quote?: string
  prompt?: string
  /** Send the prompt straight away (a toolbar action) instead of drafting it. */
  autoSend?: boolean
  /** A knowledge base to search in this conversation. */
  knowledgeRef?: string
}

type FloatingMenuState =
  | {
      kind: 'slash'
      blockId: string | null
      query: string
      rect: DOMRect
    }
  | {
      kind: 'page'
      blockId: string | null
      query: string
      rect: DOMRect
    }
  | {
      kind: 'mention'
      blockId: string | null
      query: string
      rect: DOMRect
    }

function emptyParagraphBlock(id = createId()): NoteBlock {
  return {
    id,
    type: 'paragraph',
    props: {},
    content: [],
    children: [],
  }
}

function ensureNonEmptyBlocks(blocks: NoteBlock[]): NoteBlock[] {
  return blocks.length ? blocks : [emptyParagraphBlock()]
}

function insertBlocksAfter(
  blocks: NoteBlock[],
  targetBlockId: string | null,
  newBlocks: NoteBlock[]
): NoteBlock[] {
  if (!newBlocks.length) return blocks
  const index = targetBlockId ? blocks.findIndex(b => b.id === targetBlockId) : blocks.length - 1
  const next = [...blocks]
  if (index >= 0) {
    next.splice(index + 1, 0, ...newBlocks)
  } else {
    next.push(...newBlocks)
  }
  return next
}

function moveBlockInList(
  blocks: NoteBlock[],
  blockId: string,
  direction: 'up' | 'down'
): NoteBlock[] {
  const index = blocks.findIndex(b => b.id === blockId)
  if (index < 0) return blocks
  const target = direction === 'up' ? index - 1 : index + 1
  if (target < 0 || target >= blocks.length) return blocks
  const next = [...blocks]
  const [moved] = next.splice(index, 1)
  next.splice(target, 0, moved)
  return next
}

function buildClipBlock(input: NoteClipInput): NoteBlock {
  return {
    id: createId(),
    type: 'clip',
    props: {
      title: input.title,
      markdown: input.markdown,
      sourceUrl: input.sourceUrl,
      sourceId: input.sourceId || '',
      favoriteType: input.favorite?.type || '',
      summary: input.favorite?.summary || '',
      metadata: JSON.stringify(input.favorite?.metadata || {}),
      expanded: false,
    },
    children: [],
  }
}

function resolveInitialBlocks(page: NotePage): NoteBlock[] {
  if (page.blocks !== null && page.blocks !== undefined) {
    return ensureNonEmptyBlocks(fitSchema(page.blocks))
  }
  return ensureNonEmptyBlocks(parseLegacyNoteContent(page.content || ''))
}

function InlineReviewCards({
  suggestions,
  existingIds,
  busy,
  errors,
  onReview,
  onDiscuss,
  onContinueResearch,
}: {
  suggestions: NoteSuggestion[]
  existingIds: Set<string>
  busy: boolean
  errors: Record<string, string>
  onReview: (suggestion: NoteSuggestion, accept: boolean) => void
  onDiscuss: (suggestion: NoteSuggestion) => void
  onContinueResearch?: (suggestion: NoteSuggestion) => void
}) {
  const { t } = useTranslation()
  if (!suggestions.length) return null

  return (
    <div className="space-y-2 py-1">
      {suggestions.map(s => {
        const missing = s.operation !== 'insert' && !existingIds.has(s.block_id)
        const opLabel =
          {
            replace: 'Suggested replacement',
            insert: 'Suggested addition',
            delete: 'Suggested deletion',
            comment: 'Comment',
          }[s.operation] || 'Suggested edit'
        return (
          <div key={s.id} className="dt-note-inline-review" data-review-for={s.block_id}>
            <article aria-label={t('Suggested edit')} tabIndex={-1} className="dt-note-review-card">
              <header>
                <span>
                  <Sparkles size={15} />
                  {t(opLabel)}
                </span>
                <div>
                  <button
                    type="button"
                    className="dt-note-button"
                    disabled={busy}
                    onClick={() => onReview(s, false)}
                  >
                    <X size={14} />
                    {t('Dismiss suggestion')}
                  </button>
                  <button
                    type="button"
                    className="dt-note-button dt-note-review-accept"
                    disabled={busy || missing}
                    onClick={() =>
                      researchOutline(s) ? onContinueResearch?.(s) : onReview(s, true)
                    }
                  >
                    <Check size={14} />
                    {t(
                      researchOutline(s)
                        ? 'Research this outline'
                        : s.operation === 'comment'
                          ? 'Resolve'
                          : 'Accept'
                    )}
                  </button>
                </div>
              </header>
              {missing && (
                <p role="status" className="dt-note-review-error">
                  {t(
                    'The original block was removed. Restore it to review this suggestion, or dismiss it.'
                  )}
                </p>
              )}
              {errors[s.id] && (
                <p role="alert" className="dt-note-review-error">
                  {errors[s.id]}
                </p>
              )}
              {s.explanation && (
                <details className="dt-note-review-reason">
                  <summary>{t('Why this change')}</summary>
                  <p>{s.explanation}</p>
                </details>
              )}
              {s.operation === 'delete' ? (
                <p>{t('Accept to remove the highlighted block.')}</p>
              ) : (
                <div className="dt-note-review-content">
                  <NoteSuggestionContent blocks={s.blocks} markdown={s.markdown} />
                </div>
              )}
              <button
                type="button"
                className="dt-note-button"
                disabled={busy}
                onClick={() => onDiscuss(s)}
              >
                <MessageSquare size={14} />
                {t('Discuss')}
              </button>
            </article>
          </div>
        )
      })}
    </div>
  )
}

export default function NoteEditor({
  page,
  suggestions,
  reviewBusy,
  reviewErrors = {},
  onContinueResearch,
  onReview,
  onDiscuss,
  onChange,
  onReady,
  onAI,
  threads,
  activeThread,
  threadsInteractive,
  onOpenThread,
  onDeleteThread,
  onFocusBlock,
  embedded = false,
  readOnly = false,
  focusMode = false,
  typewriterMode = false,
  onSourceModeChange,
}: {
  page: NotePage
  suggestions: NoteSuggestion[]
  reviewBusy: boolean
  reviewErrors?: Record<string, string>
  onContinueResearch: (suggestion: NoteSuggestion) => void
  onReview: (suggestion: NoteSuggestion, accept: boolean) => void
  onDiscuss: (suggestion: NoteSuggestion) => void
  onChange: (blocks: NoteBlock[]) => void
  onReady: (handle: NoteEditorHandle) => void
  onAI: (ask: NoteAsk) => void
  threads: NoteThreadView[]
  activeThread: { sessionId: string | null; blockId: string } | null
  threadsInteractive: boolean
  onOpenThread: (sessionId: string) => void
  onDeleteThread: (sessionId: string) => Promise<void>
  /** The block the learner clicked or moved the cursor into. */
  onFocusBlock?: (blockId: string) => void
  embedded?: boolean
  readOnly?: boolean
  focusMode?: boolean
  typewriterMode?: boolean
  onSourceModeChange?: (enabled: boolean) => void
}) {
  const { t, i18n } = useTranslation()
  const router = useRouter()

  const initialBlocks = useMemo(() => resolveInitialBlocks(page), [page.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const [blocks, setBlocks] = useState<NoteBlock[]>(initialBlocks)
  const [editorMarkdown, setEditorMarkdown] = useState<string>(() =>
    noteBlocksToMarkdown(initialBlocks)
  )
  const [editable, setEditable] = useState(true)

  const [menu, setMenu] = useState<FloatingMenuState | null>(null)
  const [menuSelectedIndex, setMenuSelectedIndex] = useState(0)
  const [pageSummaries, setPageSummaries] = useState<NoteSummary[] | null>(null)
  const [pagesLoading, setPagesLoading] = useState(false)

  const containerRef = useRef<HTMLDivElement>(null)
  const [containerEl, setContainerEl] = useState<HTMLDivElement | null>(null)
  const attachContainer = useCallback((el: HTMLDivElement | null) => {
    containerRef.current = el
    setContainerEl(el)
  }, [])

  const blocksRef = useRef<NoteBlock[]>(blocks)
  blocksRef.current = blocks

  const markTextRef = useRef<MarkdownEditorHandle | null>(null)
  const sourceModeRef = useRef(false)
  const activeBlockIdRef = useRef<string | null>(blocks[0]?.id ?? null)
  const changeListenersRef = useRef(new Set<() => void>())

  const uploadInputRef = useRef<HTMLInputElement>(null)
  const uploadAnchorRef = useRef<string | null>(null)
  const uploadRetryRef = useRef<string | null>(null)

  const latestRef = useRef({ onChange, onReady, onAI, onFocusBlock, onSourceModeChange })
  useLayoutEffect(() => {
    latestRef.current = { onChange, onReady, onAI, onFocusBlock, onSourceModeChange }
  }, [onChange, onReady, onAI, onFocusBlock, onSourceModeChange])

  const markerEditor = useMemo(
    () => ({
      onChange: (cb: () => void) => {
        changeListenersRef.current.add(cb)
        return () => {
          changeListenersRef.current.delete(cb)
        }
      },
    }),
    []
  )

  const commitBlocks = useCallback((nextBlocks: NoteBlock[], emitToParent = true) => {
    const normalized = ensureNonEmptyBlocks(nextBlocks)
    const nextMd = noteBlocksToMarkdown(normalized)
    blocksRef.current = normalized
    setBlocks(normalized)
    setEditorMarkdown(nextMd)
    changeListenersRef.current.forEach(cb => cb())
    if (emitToParent) {
      latestRef.current.onChange(normalized)
    }
  }, [])

  const updateRichBlock = useCallback(
    (blockId: string, updater: (prev: NoteBlock) => NoteBlock, emitToParent = true) => {
      const current = blocksRef.current
      const existing = current.find(b => b.id === blockId)
      if (!existing) return
      const updated = updater(existing)
      if (updated === existing) return

      const nextBlocks = current.map(b => (b.id === blockId ? updated : b))
      blocksRef.current = nextBlocks
      setBlocks(nextBlocks)
      changeListenersRef.current.forEach(cb => cb())

      const updatedInMuya =
        !sourceModeRef.current &&
        Boolean(markTextRef.current?.updateDeepTutorBlock(blockId, updated, 'user'))
      if (!updatedInMuya) {
        setEditorMarkdown(noteBlocksToMarkdown(nextBlocks))
      }

      if (emitToParent) {
        latestRef.current.onChange(nextBlocks)
      }
    },
    []
  )

  // Reset editor state cleanly when switching pages (even if mounted without key change)
  const pageIdRef = useRef(page.id)
  useEffect(() => {
    if (pageIdRef.current !== page.id) {
      pageIdRef.current = page.id
      const fresh = resolveInitialBlocks(page)
      blocksRef.current = fresh
      setBlocks(fresh)
      setEditorMarkdown(noteBlocksToMarkdown(fresh))
      activeBlockIdRef.current = fresh[0]?.id ?? null
      setMenu(null)
    }
  }, [page])

  const uploadAssetFile = useCallback(
    async (file: File): Promise<string> => {
      const body = new FormData()
      body.append('file', file)
      const res = await apiFetch(apiUrl(`/api/documents/${page.id}/assets`), {
        method: 'POST',
        body,
      })
      if (!res.ok) {
        const error = await res.json().catch(() => ({}))
        throw new Error(t(error.detail || 'Upload failed'))
      }
      return (await res.json()).url as string
    },
    [page.id, t]
  )

  const handleUploadFiles = useCallback(
    async (files: File[], afterBlockId?: string | null) => {
      const anchor = afterBlockId || activeBlockIdRef.current
      for (const file of files) {
        const id = createId()
        activeNoteUploads.add(id)
        const placeholder: NoteBlock = {
          id,
          type: 'noteUpload',
          props: { name: file.name, error: '' },
          children: [],
        }
        commitBlocks(insertBlocksAfter(blocksRef.current, anchor, [placeholder]), true)
        try {
          const type = noteMediaType(file)
          const url = await uploadAssetFile(file)
          const uploadedBlock: NoteBlock =
            type === 'image'
              ? {
                  id,
                  type: 'image',
                  props: { url: typeof url === 'string' ? url : '', name: file.name, caption: '' },
                  children: [],
                }
              : {
                  id,
                  type,
                  props: { url: typeof url === 'string' ? url : '', name: file.name },
                  children: [],
                }
          const currentBlocks = blocksRef.current
          if (currentBlocks.some(b => b.id === id)) {
            const replaced = currentBlocks.map(b => (b.id === id ? uploadedBlock : b))
            commitBlocks(replaced, true)
          }
          if (type === 'image') {
            markTextRef.current?.focus('end')
          }
        } catch (err) {
          updateRichBlock(
            id,
            prev => ({
              ...prev,
              props: {
                ...prev.props,
                error: t(err instanceof Error ? err.message : 'Upload failed'),
              },
            }),
            true
          )
        } finally {
          activeNoteUploads.delete(id)
        }
      }
    },
    [commitBlocks, t, updateRichBlock, uploadAssetFile]
  )

  // Listen for upload retry requests from NoteRichCard upload placeholders
  useEffect(() => {
    const retry = (event: Event) => {
      uploadRetryRef.current = (event as CustomEvent).detail.blockId
      if (uploadInputRef.current) {
        uploadInputRef.current.accept = noteMediaAccept
        uploadInputRef.current.click()
      }
    }
    const el = containerEl
    el?.addEventListener('note-upload-retry', retry)
    return () => el?.removeEventListener('note-upload-retry', retry)
  }, [containerEl])

  // Register imperative NoteEditorHandle once ready
  useEffect(() => {
    latestRef.current.onReady({
      blocks: () => blocksRef.current,
      setEditable: value => setEditable(value),
      replace: nextBlocks => {
        const fitted = nextBlocks.length ? fitSchema(nextBlocks) : [emptyParagraphBlock()]
        commitBlocks(fitted, true)
      },
      parse: markdown => parseLegacyNoteContent(markdown),
      insertClip: (title, markdown, sourceUrl, sourceId = '', favorite) => {
        const clip = buildClipBlock({ title, markdown, sourceUrl, sourceId, favorite })
        commitBlocks(insertBlocksAfter(blocksRef.current, activeBlockIdRef.current, [clip]), true)
        activeBlockIdRef.current = clip.id
      },
      insertClips: clips => {
        if (!clips.length) return
        const created = clips.map(buildClipBlock)
        commitBlocks(insertBlocksAfter(blocksRef.current, activeBlockIdRef.current, created), true)
        const lastId = created.at(-1)?.id
        if (lastId) activeBlockIdRef.current = lastId
      },
      focusBlock: id => {
        activeBlockIdRef.current = id
        const el = containerRef.current ? findNoteBlockElement(containerRef.current, id) : null
        if (el) {
          el.scrollIntoView({ block: 'center', behavior: 'smooth' })
        }
        markTextRef.current?.focusBlock(id)
      },
      insertLearningAfter: (blockId, kind, prompt) => {
        const currentBlocks = blocksRef.current
        if (!currentBlocks.some(b => b.id === blockId)) return null
        const created: NoteBlock = {
          id: createId(),
          type: 'learning',
          props: { kind, prompt, markdown: '', data: '{}', sourceUrl: '' },
          children: [],
        }
        commitBlocks(insertBlocksAfter(currentBlocks, blockId, [created]), true)
        return created.id
      },
      updateLearningPrompt: (blockId, prompt) => {
        updateRichBlock(
          blockId,
          prev =>
            prev.type === 'learning' && prev.props?.prompt !== prompt
              ? { ...prev, props: { ...prev.props, prompt } }
              : prev,
          true
        )
      },
      cursorBlockId: () => {
        const all = blocksRef.current
        if (activeBlockIdRef.current && all.some(b => b.id === activeBlockIdRef.current)) {
          return activeBlockIdRef.current
        }
        return all[0]?.id ?? null
      },
      hasBlock: id => blocksRef.current.some(b => b.id === id),
      toggleSourceMode: (force?: boolean) => {
        markTextRef.current?.toggleSourceMode(force)
      },
      openSearch: () => {
        markTextRef.current?.openSearch()
      },
    })

    const targetHash = window.location.hash.slice(1)
    if (targetHash && containerRef.current) {
      const targetEl = findNoteBlockElement(containerRef.current, targetHash)
      targetEl?.scrollIntoView({ block: 'center' })
    }

    if (page.blocks === null) {
      latestRef.current.onChange(blocksRef.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page.id])

  // Load notebook pages lazily when [[ or @ menu opens
  useEffect(() => {
    if (!menu || (menu.kind !== 'page' && menu.kind !== 'mention')) return
    let cancelled = false
    setPagesLoading(true)
    listNotes()
      .then(({ documents }) => {
        if (!cancelled) setPageSummaries(documents)
      })
      .catch(() => {
        if (!cancelled) setPageSummaries([])
      })
      .finally(() => {
        if (!cancelled) setPagesLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [menu])

  const insertRichBlockFromSlash = useCallback(
    (block: NoteBlock, focusForm = false) => {
      const split = markTextRef.current?.consumeSlashTrigger()
      if (!split) {
        commitBlocks(insertBlocksAfter(blocksRef.current, activeBlockIdRef.current, [block]), true)
      } else {
        commitBlocks([...split.beforeBlocks, block, ...split.afterBlocks], true)
      }

      setMenu(null)
      activeBlockIdRef.current = block.id
      if (focusForm) {
        requestAnimationFrame(() => {
          const el = containerRef.current
            ? findNoteBlockElement(containerRef.current, block.id)
            : null
          el?.querySelector<HTMLElement>('input, textarea')?.focus()
        })
      }
    },
    [commitBlocks]
  )

  const menuItems = useMemo<NoteMenuItem[]>(() => {
    if (!menu) return []
    const needle = menu.query.toLowerCase().trim()

    if (menu.kind === 'page') {
      const docs = pageSummaries || []
      return docs
        .filter(d => d.id !== page.id && d.title.toLowerCase().includes(needle))
        .slice(0, 15)
        .map(d => ({
          title: d.title,
          preview: 'pageLink' as const,
          previewTitle: d.title,
          subtext: t('Open linked page'),
          icon: <FileText size={19} />,
          onItemClick: () => {
            markTextRef.current?.completePageLink(d.title, `/co-writer/${d.id}`)
            setMenu(null)
          },
        }))
    }

    if (menu.kind === 'mention') {
      const docs = (pageSummaries || [])
        .filter(d => d.id !== page.id && d.title.toLowerCase().includes(needle))
        .slice(0, 12)
        .map<NoteMenuItem>(d => ({
          title: d.title,
          preview: 'pageLink',
          previewTitle: d.title,
          subtext: t('Open linked page'),
          icon: <FileText size={19} />,
          onItemClick: () => {
            markTextRef.current?.consumeAtTrigger(`[${d.title}](/co-writer/${d.id}) `)
            setMenu(null)
          },
        }))
      const suggested: NoteMenuItem[] = [
        {
          title: t('Reference a source'),
          preview: 'source',
          onItemClick: () => {
            markTextRef.current?.consumeAtTrigger('')
            setMenu(null)
            containerRef.current?.dispatchEvent(new CustomEvent('note-sources', { bubbles: true }))
          },
        },
        {
          title: t('Insert favorite'),
          preview: 'favorite',
          onItemClick: () => {
            markTextRef.current?.consumeAtTrigger('')
            setMenu(null)
            containerRef.current?.dispatchEvent(
              new CustomEvent('note-favorites', { bubbles: true })
            )
          },
        },
      ]
      return [...suggested, ...docs]
    }

    // Unified `/` and `、` insert menu: MarkText markdown blocks + DeepTutor rich/AI blocks
    const mkItem = (
      title: string,
      group: string,
      subtext: string,
      aliases: string[],
      IconComponent: typeof Info,
      action: () => void,
      preview: BlockPreviewKind,
      shortcut?: string
    ): NoteMenuItem => ({
      title: t(title),
      group: t(group),
      subtext: t(subtext),
      aliases,
      icon: <IconComponent size={19} strokeWidth={1.6} />,
      onItemClick: action,
      preview,
      shortcut,
    })

    const runMarkdown = (action: EditorBlockAction) => {
      markTextRef.current?.transformBlock(action)
      setMenu(null)
    }

    const basicItems: NoteMenuItem[] = [
      mkItem(
        'Heading 1',
        'Basic blocks',
        'Give this section a clear place in your notes.',
        ['h1', 'heading1', '标题'],
        Heading1,
        () => runMarkdown('heading-1'),
        'heading',
        '#'
      ),
      mkItem(
        'Heading 2',
        'Basic blocks',
        'Give this section a clear place in your notes.',
        ['h2', 'heading2', '标题'],
        Heading2,
        () => runMarkdown('heading-2'),
        'heading_2',
        '##'
      ),
      mkItem(
        'Heading 3',
        'Basic blocks',
        'Give this section a clear place in your notes.',
        ['h3', 'heading3', '标题'],
        Heading3,
        () => runMarkdown('heading-3'),
        'heading_3',
        '###'
      ),
      mkItem(
        'Paragraph',
        'Basic blocks',
        'Write a thought, connect it to what you know, and let the next idea follow.',
        ['text', 'p', '正文'],
        Type,
        () => runMarkdown('paragraph'),
        'paragraph'
      ),
      mkItem(
        'Bullet List',
        'Basic blocks',
        'Make room for your next idea.',
        ['ul', 'bullet', '列表'],
        List,
        () => runMarkdown('bullet-list'),
        'bullet_list',
        '-'
      ),
      mkItem(
        'Numbered List',
        'Basic blocks',
        'Make room for your next idea.',
        ['ol', 'numbered', '编号'],
        ListOrdered,
        () => runMarkdown('order-list'),
        'numbered_list',
        '1.'
      ),
      mkItem(
        'Task List',
        'Basic blocks',
        'View and update tasks from this workspace.',
        ['todo', 'checkbox', '待办'],
        CheckSquare,
        () => runMarkdown('task-list'),
        'check_list',
        '[]'
      ),
      mkItem(
        'Blockquote',
        'Basic blocks',
        'Keep the key idea in sight.',
        ['quote', '引用'],
        Quote,
        () => runMarkdown('block-quote'),
        'quote',
        '>'
      ),
      mkItem(
        'Code Block',
        'Basic blocks',
        'Explore the details',
        ['code', '代码'],
        Code,
        () => runMarkdown('code-block'),
        'code_block',
        '```'
      ),
      mkItem(
        'Table',
        'Basic blocks',
        'Arrange related ideas side by side. Stacks on small screens.',
        ['table', '表格'],
        Table2,
        () => runMarkdown('table'),
        'table'
      ),
      mkItem(
        'Horizontal Rule',
        'Basic blocks',
        'Make room for your next idea.',
        ['hr', 'divider', '分割线'],
        Minus,
        () => runMarkdown('thematic-break'),
        'divider',
        '---'
      ),
    ]
    basicItems.sort((a, b) => {
      const ia = isBasicPreviewKind(a.preview) ? basicPreviewKinds.indexOf(a.preview) : 999
      const ib = isBasicPreviewKind(b.preview) ? basicPreviewKinds.indexOf(b.preview) : 999
      return ia - ib
    })

    const allItems: NoteMenuItem[] = [
      mkItem(
        'Ask Dito',
        'Suggested',
        'Write, explain or improve this part of your note.',
        ['ai', '生成', '续写'],
        Sparkles,
        () => {
          const split = markTextRef.current?.consumeSlashTrigger()
          let nextId = menu.blockId || activeBlockIdRef.current
          if (split) {
            const combined = [...split.beforeBlocks, ...split.afterBlocks]
            if (combined.length) {
              commitBlocks(combined, true)
            } else {
              const fallback = emptyParagraphBlock(split.anchorBlockId || createId())
              commitBlocks([fallback], true)
              nextId = fallback.id
            }
          }
          setMenu(null)
          const bid = nextId || blocksRef.current[0]?.id || ''
          latestRef.current.onAI({ blockId: bid })
        },
        'ai'
      ),
      mkItem(
        'Reference a source',
        'Suggested',
        'Bring in a passage from your reading, chats or knowledge bases.',
        ['source', '引用', '知识'],
        BookOpen,
        () => {
          markTextRef.current?.transformBlock('paragraph')
          setMenu(null)
          containerRef.current?.dispatchEvent(new CustomEvent('note-sources', { bubbles: true }))
        },
        'source'
      ),
      mkItem(
        'Insert favorite',
        'Suggested',
        'Keep an original answer with its source.',
        ['favorite', '收藏'],
        Bookmark,
        () => {
          markTextRef.current?.transformBlock('paragraph')
          setMenu(null)
          containerRef.current?.dispatchEvent(new CustomEvent('note-favorites', { bubbles: true }))
        },
        'favorite'
      ),
      ...basicItems,
      mkItem(
        'Callout',
        'Basic blocks',
        'Highlight a key idea, tip or warning.',
        ['callout', '标注', '提示'],
        Info,
        () =>
          insertRichBlockFromSlash(
            { id: createId(), type: 'callout', props: { tone: 'tip' }, content: [], children: [] },
            true
          ),
        'callout'
      ),
      mkItem(
        'Page link',
        'Basic blocks',
        'Link to another notebook page.',
        ['page', '页面', '链接'],
        FileText,
        () => {
          setMenu({
            kind: 'page',
            blockId: menu.blockId,
            query: '',
            rect: menu.rect,
          })
          setMenuSelectedIndex(0)
        },
        'pageLink',
        '[['
      ),
      ...(
        [
          ['image', 'Image', ImageIcon, 'image/png,image/jpeg,image/gif,image/webp', '图片'],
          ['video', 'Video', Film, 'video/mp4', '视频'],
          ['audio', 'Audio recording', Music, 'audio/mpeg,audio/wav', '音频'],
          ['file', 'Files', Upload, noteMediaAccept, '文件'],
        ] as const
      ).map(([key, label, IconComponent, accept, alias]) =>
        mkItem(
          label,
          'Media',
          'Upload a file to this page.',
          [key, alias],
          IconComponent,
          () => {
            markTextRef.current?.transformBlock('paragraph')
            setMenu(null)
            if (uploadInputRef.current) {
              uploadAnchorRef.current = menu.blockId || activeBlockIdRef.current
              uploadRetryRef.current = null
              uploadInputRef.current.accept = accept
              uploadInputRef.current.click()
            }
          },
          key
        )
      ),
      mkItem(
        'Web bookmark',
        'Media',
        'Save a link with a title and a short description.',
        ['bookmark', '书签'],
        Bookmark,
        () =>
          insertRichBlockFromSlash(
            { id: createId(), type: 'webCard', props: { mode: 'bookmark' }, children: [] },
            true
          ),
        'bookmark'
      ),
      mkItem(
        'Embed',
        'Media',
        'Display an external page that allows embedding.',
        ['embed', '嵌入'],
        Globe,
        () =>
          insertRichBlockFromSlash(
            { id: createId(), type: 'webCard', props: { mode: 'embed' }, children: [] },
            true
          ),
        'embed'
      ),
      mkItem(
        'HTML',
        'Media',
        'Preview HTML inside an isolated frame.',
        ['html', '网页'],
        FileCode,
        () =>
          insertRichBlockFromSlash(
            { id: createId(), type: 'htmlEmbed', props: { source: '' }, children: [] },
            true
          ),
        'htmlEmbed'
      ),
      ...(['table', 'board', 'list'] as const).map(view =>
        mkItem(
          { table: 'Task table', board: 'Task board', list: 'Task list' }[view],
          'Linked views',
          'View and update tasks from this workspace.',
          ['task', view, '任务', { table: '表格', board: '看板', list: '列表' }[view]],
          Table2,
          () =>
            insertRichBlockFromSlash({
              id: createId(),
              type: 'taskView',
              props: { view },
              children: [],
            }),
          `task_${view}`
        )
      ),
      mkItem(
        'Table of contents',
        'Advanced blocks',
        'Jump to headings; updates as your page changes.',
        ['toc', '目录'],
        ListTree,
        () =>
          insertRichBlockFromSlash({
            id: createId(),
            type: 'tableOfContents',
            props: {},
            children: [],
          }),
        'toc'
      ),
      mkItem(
        'Math formula',
        'Advanced blocks',
        'Write a mathematical expression using LaTeX.',
        ['math', '公式'],
        Sigma,
        () => runMarkdown('math-block'),
        'math',
        '$$'
      ),
      mkItem(
        'Mermaid Diagram',
        'Advanced blocks',
        'Diagram',
        ['mermaid', 'diagram', '流程图'],
        Network,
        () => runMarkdown('mermaid'),
        'mermaid'
      ),
      ...([1, 2, 3] as const).map(level =>
        mkItem(
          `Toggle heading ${level}`,
          'Advanced blocks',
          'Keep supporting notes inside a collapsible heading.',
          ['toggle', '折叠', `h${level}`],
          [Heading1, Heading2, Heading3][level - 1],
          () =>
            insertRichBlockFromSlash(
              {
                id: createId(),
                type: 'toggleHeading',
                props: { level, collapsed: false },
                content: [],
                children: [],
              },
              true
            ),
          `toggle_heading_${level}`
        )
      ),
      ...([2, 3, 4, 5] as const).map(count =>
        mkItem(
          `${count} columns`,
          'Advanced blocks',
          'Arrange related ideas side by side. Stacks on small screens.',
          ['columns', '列', String(count)],
          Columns2,
          () =>
            insertRichBlockFromSlash(
              {
                id: createId(),
                type: 'noteColumns',
                props: {},
                children: Array.from({ length: count }, () => ({
                  id: createId(),
                  type: 'noteColumn',
                  props: {},
                  children: [emptyParagraphBlock()],
                })),
              },
              true
            ),
          `columns_${count}`
        )
      ),
      mkItem(
        'Date',
        'Inline',
        'Add an editable date in your text.',
        ['date', '日期'],
        CalendarDays,
        () => {
          markTextRef.current?.insertInlineText(`${new Date().toLocaleDateString('en-CA')} `)
          setMenu(null)
        },
        'date'
      ),
      mkItem(
        'Inline formula',
        'Inline',
        'Place a formula within a sentence.',
        ['inline math', '行内公式'],
        Sigma,
        () => {
          markTextRef.current?.insertInlineText('$x^2$ ')
          setMenu(null)
        },
        'inlineMath',
        '$…$'
      ),
      ...LEARNING_KINDS.map(({ kind, label, alias, Icon }) =>
        mkItem(
          label,
          'Learning',
          'Create learning material grounded in this page.',
          [kind, alias],
          Icon,
          () =>
            insertRichBlockFromSlash(
              {
                id: createId(),
                type: 'learning',
                props: { kind, prompt: '', markdown: '', data: '{}', sourceUrl: '' },
                children: [],
              },
              true
            ),
          ({ image: 'generated_image', audio: 'podcast' }[kind] || kind) as BlockPreviewKind
        )
      ),
    ]

    if (!needle) return allItems
    return allItems.filter(item =>
      [item.title, ...(item.aliases || [])].some(candidate =>
        candidate.toLowerCase().includes(needle)
      )
    )
  }, [commitBlocks, insertRichBlockFromSlash, menu, page.id, pageSummaries, t])

  // Keyboard navigation while unified insert/page menu is open
  useEffect(() => {
    if (!menu) return
    const handleMenuKeyDown = (event: KeyboardEvent) => {
      if (!menuItems.length && event.key !== 'Escape') return
      if (event.key === 'ArrowDown') {
        event.preventDefault()
        event.stopPropagation()
        setMenuSelectedIndex(prev => (prev + 1) % menuItems.length)
      } else if (event.key === 'ArrowUp') {
        event.preventDefault()
        event.stopPropagation()
        setMenuSelectedIndex(prev => (prev - 1 + menuItems.length) % menuItems.length)
      } else if (event.key === 'Enter' || event.key === 'Tab') {
        const picked = menuItems[menuSelectedIndex] || menuItems[0]
        if (picked) {
          event.preventDefault()
          event.stopPropagation()
          picked.onItemClick()
        }
      } else if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        setMenu(null)
      }
    }
    window.addEventListener('keydown', handleMenuKeyDown, true)
    return () => window.removeEventListener('keydown', handleMenuKeyDown, true)
  }, [menu, menuItems, menuSelectedIndex])

  const existingBlockIds = useMemo(() => new Set(blocks.map(b => b.id)), [blocks])

  const pendingSuggestions = useMemo(
    () => suggestions.filter(s => s.status === 'pending'),
    [suggestions]
  )

  const renderDeepTutorBlock = useCallback(
    (slot: DeepTutorPortalSlot) => {
      const fromState = blocksRef.current.find(b => b.id === slot.blockId)
      const fromRaw = parseDeepTutorBlockJson(slot.rawText)
      const block: NoteBlock =
        fromState ||
        fromRaw ||
        (slot.payload && typeof slot.payload.type === 'string'
          ? {
              id: slot.blockId,
              type: String(slot.payload.type),
              props:
                slot.payload.props && typeof slot.payload.props === 'object'
                  ? (slot.payload.props as Record<string, unknown>)
                  : {},
              ...(slot.payload.content !== undefined ? { content: slot.payload.content } : {}),
              children: Array.isArray(slot.payload.children)
                ? (slot.payload.children as NoteBlock[])
                : [],
            }
          : emptyParagraphBlock(slot.blockId))

      return (
        <NoteRichCard
          block={block}
          allBlocks={blocks}
          readOnly={!editable || readOnly}
          onUpdate={(id, updater) => updateRichBlock(id, updater, true)}
          onRemove={id => commitBlocks(blocksRef.current.filter(b => b.id !== id), true)}
          onMove={(id, direction) =>
            commitBlocks(moveBlockInList(blocksRef.current, id, direction), true)
          }
          onAsk={id => latestRef.current.onAI({ blockId: id })}
        />
      )
    },
    [blocks, commitBlocks, editable, updateRichBlock]
  )

  const menuCoords = useMemo(() => {
    if (!menu) return null
    const menuWidth = Math.min(300, Math.max(220, window.innerWidth - 24))
    const hostRect = embedded && containerEl ? containerEl.getBoundingClientRect() : null
    const minLeft = hostRect ? Math.max(12, hostRect.left + 4) : 12
    const maxLeft = hostRect
      ? Math.max(minLeft, Math.min(window.innerWidth - menuWidth - 12, hostRect.right - menuWidth - 4))
      : Math.max(12, window.innerWidth - menuWidth - 12)
    const left = Math.min(Math.max(minLeft, menu.rect.left), maxLeft)
    const top = Math.min(menu.rect.bottom + 8, Math.max(12, window.innerHeight - 360))
    return { left, top }
  }, [containerEl, embedded, menu])

  const contextMenuExtras = useMemo(
    () => ({
      onAskAI: (
        ctx: {
          blockId: string | null
          selectedText: string
          sectionText: string | null
        },
        instruction?: string
      ) => {
        const resolvedBlockId =
          ctx.blockId || activeBlockIdRef.current || blocksRef.current[0]?.id || ''
        const quote = (ctx.sectionText || ctx.selectedText).trim() || undefined
        latestRef.current.onAI({
          blockId: resolvedBlockId,
          quote,
          prompt: instruction || undefined,
          autoSend: Boolean(instruction && quote),
        })
      },
      onInsertPageLink: (ctx: { blockId: string | null; cursorRect: DOMRect }) => {
        setMenuSelectedIndex(0)
        setMenu({
          kind: 'page',
          blockId: ctx.blockId || activeBlockIdRef.current,
          query: '',
          rect: ctx.cursorRect,
        })
      },
      onInsertSource: () => {
        containerRef.current?.dispatchEvent(new CustomEvent('note-sources', { bubbles: true }))
      },
      onInsertFavorite: () => {
        containerRef.current?.dispatchEvent(
          new CustomEvent('note-favorites', { bubbles: true })
        )
      },
      onUploadMedia: (ctx: { blockId: string | null }) => {
        if (!uploadInputRef.current) return
        uploadAnchorRef.current = ctx.blockId || activeBlockIdRef.current
        uploadRetryRef.current = null
        uploadInputRef.current.accept = noteMediaAccept
        uploadInputRef.current.click()
      },
      onInsertRichBlock: (kind: string, ctx: { blockId: string | null }) => {
        const anchorId = ctx.blockId || activeBlockIdRef.current
        const block: NoteBlock =
          kind === 'tableOfContents'
            ? { id: createId(), type: 'tableOfContents', props: {}, children: [] }
            : kind === 'taskTable'
              ? { id: createId(), type: 'taskView', props: { view: 'table' }, children: [] }
              : {
                  id: createId(),
                  type: 'learning',
                  props: { kind, prompt: '', markdown: '', data: '{}', sourceUrl: '' },
                  children: [],
                }
        commitBlocks(insertBlocksAfter(blocksRef.current, anchorId, [block]), true)
        activeBlockIdRef.current = block.id
      },
    }),
    [commitBlocks]
  )

  return (
    <div
      className="dt-note-editor"
      ref={attachContainer}
      data-embedded={embedded ? 'true' : undefined}
      data-focus-mode={focusMode ? 'true' : undefined}
      data-typewriter-mode={typewriterMode ? 'true' : undefined}
      onPointerDownCapture={event => {
        const target = event.target as HTMLElement | null
        if (target?.closest('.dt-note-orbs, .dt-note-ask-orb')) return
        const el = target?.closest<HTMLElement>('[data-note-block-id]')
        const id = el?.dataset.noteBlockId
        if (id) {
          activeBlockIdRef.current = id
          latestRef.current.onFocusBlock?.(id)
        }
      }}
    >
      <input
        ref={uploadInputRef}
        type="file"
        accept={noteMediaAccept}
        className="hidden"
        onChange={async e => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (!file) return
          const retryId = uploadRetryRef.current
          uploadRetryRef.current = null
          if (retryId) {
            activeNoteUploads.add(retryId)
            updateRichBlock(
              retryId,
              prev => ({
                ...prev,
                props: { ...prev.props, name: file.name, error: '' },
              }),
              true
            )
            try {
              const type = noteMediaType(file)
              const url = await uploadAssetFile(file)
              const uploaded: NoteBlock =
                type === 'image'
                  ? {
                      id: retryId,
                      type: 'image',
                      props: {
                        url: typeof url === 'string' ? url : '',
                        name: file.name,
                        caption: '',
                      },
                      children: [],
                    }
                  : {
                      id: retryId,
                      type,
                      props: { url: typeof url === 'string' ? url : '', name: file.name },
                      children: [],
                    }
              const nextBlocks = blocksRef.current.map(b => (b.id === retryId ? uploaded : b))
              commitBlocks(nextBlocks, true)
            } catch (err) {
              updateRichBlock(
                retryId,
                prev => ({
                  ...prev,
                  props: {
                    ...prev.props,
                    error: t(err instanceof Error ? err.message : 'Upload failed'),
                  },
                }),
                true
              )
            } finally {
              activeNoteUploads.delete(retryId)
            }
            return
          }
          await handleUploadFiles([file], uploadAnchorRef.current)
        }}
      />

      <MarkdownEditor
        ref={markTextRef}
        mode="notebook"
        embedded={embedded}
        markdown={editorMarkdown}
        blocks={blocks}
        language={i18n?.language}
        readOnly={!editable || readOnly}
        focusMode={focusMode}
        typewriterMode={typewriterMode}
        enableSearch
        enableSourceMode
        contextMenuExtras={contextMenuExtras}
        renderDeepTutorBlock={renderDeepTutorBlock}
        onSourceModeChange={enabled => {
          sourceModeRef.current = enabled
          if (enabled) {
            setMenu(null)
          }
          latestRef.current.onSourceModeChange?.(enabled)
        }}
        onChange={(nextMarkdown, nextBlocks) => {
          const normalized = ensureNonEmptyBlocks(nextBlocks)
          blocksRef.current = normalized
          setBlocks(normalized)
          setEditorMarkdown(nextMarkdown)
          changeListenersRef.current.forEach(cb => cb())
          latestRef.current.onChange(normalized)
        }}
        onActiveBlockChange={blockId => {
          if (blockId) {
            activeBlockIdRef.current = blockId
            latestRef.current.onFocusBlock?.(blockId)
          }
        }}
        onTriggerSlash={trigger => {
          setMenuSelectedIndex(0)
          setMenu({
            kind: 'slash',
            blockId: trigger.blockId,
            query: trigger.query,
            rect: trigger.rect,
          })
        }}
        onCloseSlash={() => setMenu(prev => (prev?.kind === 'slash' ? null : prev))}
        onTriggerPageLink={trigger => {
          setMenuSelectedIndex(0)
          setMenu({
            kind: 'page',
            blockId: trigger.blockId,
            query: trigger.query,
            rect: trigger.rect,
          })
        }}
        onClosePageLink={() => setMenu(prev => (prev?.kind === 'page' ? null : prev))}
        onTriggerMention={trigger => {
          setMenuSelectedIndex(0)
          setMenu({
            kind: 'mention',
            blockId: trigger.blockId,
            query: trigger.query,
            rect: trigger.rect,
          })
        }}
        onCloseMention={() => setMenu(prev => (prev?.kind === 'mention' ? null : prev))}
        onRequestAsk={({ blockId }) => {
          const resolved = blockId || activeBlockIdRef.current || blocksRef.current[0]?.id || ''
          latestRef.current.onAI({ blockId: resolved })
        }}
        onOpenLink={href => {
          const clean = safeNoteUrl(href)
          if (clean?.startsWith('/co-writer/')) {
            router.push(clean)
          }
        }}
        onUploadFiles={(files, afterBlockId) => {
          void handleUploadFiles(files, afterBlockId)
        }}
      />

      {pendingSuggestions.length > 0 && (
        <div className="dt-note-reviews-tray">
          <InlineReviewCards
            suggestions={pendingSuggestions}
            existingIds={existingBlockIds}
            busy={reviewBusy}
            errors={reviewErrors}
            onReview={onReview}
            onDiscuss={onDiscuss}
            onContinueResearch={onContinueResearch}
          />
        </div>
      )}

      <NoteThreadMarkers
        editor={markerEditor}
        container={containerEl}
        threads={threads}
        activeSessionId={activeThread?.sessionId ?? null}
        activeBlockId={activeThread?.blockId ?? null}
        interactive={threadsInteractive}
        onOpen={onOpenThread}
        onDelete={onDeleteThread}
        onAsk={blockId => latestRef.current.onAI({ blockId })}
      />

      {activeThread && (
        <style>{`.dt-note-editor [data-note-block-id="${CSS.escape(activeThread.blockId)}"] { background: var(--dt-note-anchor-bg); box-shadow: -6px 0 0 var(--dt-note-anchor-bg), 6px 0 0 var(--dt-note-anchor-bg); border-radius: 6px; }`}</style>
      )}
      {pendingSuggestions
        .filter(s => s.operation !== 'insert' && existingBlockIds.has(s.block_id))
        .map(s => (
          <style
            key={`review-highlight-${s.id}`}
          >{`.dt-note-editor [data-note-block-id="${CSS.escape(s.block_id)}"] { background: color-mix(in srgb, var(--primary) 5%, transparent); box-shadow: -4px 0 0 color-mix(in srgb, var(--primary) 5%, transparent), 4px 0 0 color-mix(in srgb, var(--primary) 5%, transparent); border-radius: 6px; }`}</style>
        ))}

      {menu &&
        menuCoords &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            style={{
              position: 'fixed',
              left: `${menuCoords.left}px`,
              top: `${menuCoords.top}px`,
              zIndex: 70,
            }}
          >
            <NoteInsertMenu
              items={menuItems}
              selectedIndex={menuSelectedIndex}
              loadingState={pagesLoading ? 'loading' : 'loaded'}
              onItemClick={item => item.onItemClick()}
              onClose={() => setMenu(null)}
            />
          </div>,
          document.body
        )}
    </div>
  )
}
