'use client'

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import {
  CodeBlockLanguageSelector,
  EmojiSelector,
  FootnoteTool,
  ImageEditTool,
  ImageResizeBar,
  ImageToolBar,
  LinkTools,
  Muya,
  ParagraphFrontButton,
  ParagraphFrontMenu,
  PreviewToolBar,
  TableColumnToolbar,
  TableDragBar,
  TableRowColumMenu,
  de as muyaDe,
  en as muyaEn,
  es as muyaEs,
  fr as muyaFr,
  ja as muyaJa,
  ko as muyaKo,
  pt as muyaPt,
  zh as muyaZh,
  zhTW as muyaZhTW,
  type IDeepTutorBlockSlot,
  type ILocale,
  type IMuyaPluginEntry,
} from '@marktext/muya'
import type { NoteBlock } from '@/lib/notes-api'
import { blockPreview } from '../../notes/model/blocks'
import {
  markTextMarkdownToNoteBlocks,
  noteBlocksToMarkTextMarkdown,
} from '../model/document-bridge'
import { MarkTextSearchBar } from './MarkTextSearchBar'
import { MarkTextSourceView } from './MarkTextSourceView'
import './marktext-sandbox.css'

export type MarkTextMode = 'notebook' | 'document' | 'compact'

export type MarkTextFormatType =
  | 'strong'
  | 'em'
  | 'u'
  | 'del'
  | 'mark'
  | 'inline_code'
  | 'inline_math'
  | 'link'
  | 'clear'

export type MarkTextBlockAction =
  | 'paragraph'
  | 'heading-1'
  | 'heading-2'
  | 'heading-3'
  | 'bullet-list'
  | 'order-list'
  | 'task-list'
  | 'block-quote'
  | 'code-block'
  | 'table'
  | 'math-block'
  | 'mermaid'
  | 'thematic-break'

export interface MarkTextSelectionInfo {
  blockId: string | null
  text: string
  rect: DOMRect
  formats: string[]
  isLink: boolean
  linkHref: string
}

export type DeepTutorPortalSlot = IDeepTutorBlockSlot

export interface MarkTextEditorHandle {
  focus: (position?: 'start' | 'end') => void
  getMarkdown: () => string
  setMarkdown: (markdown: string, autoFocus?: boolean) => void
  getBlocks: () => NoteBlock[]
  format: (type: MarkTextFormatType) => void
  setLink: (href: string) => void
  transformBlock: (action: MarkTextBlockAction) => void
  consumeSlashTrigger: () => {
    beforeMarkdown: string
    afterMarkdown: string
    beforeBlocks: NoteBlock[]
    afterBlocks: NoteBlock[]
    anchorBlockId: string | null
  } | null
  completePageLink: (title: string, href: string) => void
  consumeAtTrigger: (replacement?: string) => void
  insertInlineText: (text: string) => void
  insertImageMarkdown: (alt: string, url: string) => void
  replaceLinkText: (text: string, href: string) => void
  updateDeepTutorBlock: (
    blockId: string,
    payloadOrBlock: NoteBlock | Record<string, unknown>,
    source?: 'user' | 'api'
  ) => boolean
  getDeepTutorBlocks: () => DeepTutorPortalSlot[]
  openSearch: (withReplace?: boolean) => void
  closeSearch: () => void
  toggleSourceMode: (force?: boolean) => void
  undo: () => void
  redo: () => void
  getMuya: () => Muya | null
}

export interface MarkTextEditorProps {
  mode?: MarkTextMode
  embedded?: boolean
  value?: string
  markdown?: string
  blocks?: NoteBlock[]
  language?: string
  readOnly?: boolean
  focusMode?: boolean
  typewriterMode?: boolean
  enableSearch?: boolean
  enableSourceMode?: boolean
  sourceMode?: boolean
  autoFocus?: boolean
  placeholder?: string
  testId?: string
  ariaLabel?: string
  className?: string
  editorClassName?: string
  style?: CSSProperties
  minHeight?: number | string
  maxHeight?: number | string
  onChange?: (nextMarkdown: string, nextBlocks: NoteBlock[]) => void
  onBlocksChange?: (nextBlocks: NoteBlock[]) => void
  onPortalSlotsChange?: (slots: DeepTutorPortalSlot[]) => void
  renderDeepTutorBlock?: (slot: DeepTutorPortalSlot) => ReactNode
  onSourceModeChange?: (enabled: boolean) => void
  onFocus?: () => void
  onBlur?: () => void
  onActiveBlockChange?: (blockId: string | null) => void
  onSelectionChange?: (info: MarkTextSelectionInfo | null) => void
  onTriggerSlash?: (trigger: {
    blockId: string | null
    query: string
    triggerChar: '/' | '、'
    rect: DOMRect
  }) => void
  onCloseSlash?: () => void
  onTriggerPageLink?: (trigger: {
    blockId: string | null
    query: string
    rect: DOMRect
  }) => void
  onClosePageLink?: () => void
  onTriggerMention?: (trigger: {
    blockId: string | null
    query: string
    rect: DOMRect
  }) => void
  onCloseMention?: () => void
  onRequestAsk?: (payload: {
    blockId: string | null
    anchorRect: DOMRect
    before: string
  }) => void
  onOpenLink?: (href: string) => void
  onUploadFiles?: (files: File[], afterBlockId: string | null) => void
  onSubmit?: () => void
  onCancel?: () => void
  onScroll?: (event: React.UIEvent<HTMLDivElement>) => void
}

interface MuyaOutmostChild {
  blockName?: string
  domNode?: HTMLElement | null
  next?: MuyaOutmostChild | null
  firstContentInDescendant?: () => MuyaContentBlock | null
  lastContentInDescendant?: () => MuyaContentBlock | null
}

interface MuyaContentBlock {
  blockName?: string
  text: string
  domNode?: HTMLElement | null
  outMostBlock?: MuyaOutmostChild | null
  setCursor: (start: number, end: number, focus?: boolean) => void
  getCursor?: () => { start?: { offset: number }; end?: { offset: number } } | null
  format: (type: string) => void
  getFormatsInRange?: (range?: unknown) => {
    formats?: { type: string; tag?: string; attr?: { href?: string } }[]
  }
}

function asPluginEntry(plugin: unknown): IMuyaPluginEntry {
  return { plugin: plugin as IMuyaPluginEntry['plugin'] }
}

const FULL_PLUGIN_ENTRIES: IMuyaPluginEntry[] = [
  asPluginEntry(EmojiSelector),
  asPluginEntry(FootnoteTool),
  asPluginEntry(ImageEditTool),
  asPluginEntry(ImageResizeBar),
  asPluginEntry(ImageToolBar),
  asPluginEntry(CodeBlockLanguageSelector),
  asPluginEntry(LinkTools),
  asPluginEntry(ParagraphFrontButton),
  asPluginEntry(ParagraphFrontMenu),
  asPluginEntry(PreviewToolBar),
  asPluginEntry(TableColumnToolbar),
  asPluginEntry(TableDragBar),
  asPluginEntry(TableRowColumMenu),
]

const COMPACT_PLUGIN_ENTRIES: IMuyaPluginEntry[] = [
  asPluginEntry(EmojiSelector),
  asPluginEntry(ImageEditTool),
  asPluginEntry(ImageResizeBar),
  asPluginEntry(ImageToolBar),
  asPluginEntry(CodeBlockLanguageSelector),
  asPluginEntry(LinkTools),
  asPluginEntry(PreviewToolBar),
]

function resolvePluginsForMode(mode: MarkTextMode): IMuyaPluginEntry[] {
  return mode === 'compact' ? COMPACT_PLUGIN_ENTRIES : FULL_PLUGIN_ENTRIES
}

function resolveMuyaLocale(language?: string): ILocale {
  const code = (language || '').toLowerCase()
  if (code === 'zh-tw' || code === 'zh_tw' || code === 'zh-hant') return muyaZhTW
  if (code.startsWith('zh')) return muyaZh
  if (code.startsWith('ja')) return muyaJa
  if (code.startsWith('ko')) return muyaKo
  if (code.startsWith('de')) return muyaDe
  if (code.startsWith('es')) return muyaEs
  if (code.startsWith('fr')) return muyaFr
  if (code.startsWith('pt')) return muyaPt
  return muyaEn
}

function getOutmostChildren(muya: Muya): MuyaOutmostChild[] {
  const scrollPage = muya.editor?.scrollPage as unknown as {
    children?: { head?: MuyaOutmostChild | null }
  }
  const nodes: MuyaOutmostChild[] = []
  let cur = scrollPage?.children?.head || null
  while (cur) {
    nodes.push(cur)
    cur = cur.next || null
  }
  return nodes
}

function stampBlockIds(muya: Muya, blocks: NoteBlock[]) {
  const domBlocks = getOutmostChildren(muya)
  for (let i = 0; i < domBlocks.length; i++) {
    const node = domBlocks[i]
    const dom = node?.domNode
    if (!dom) continue
    // DeepTutor atomic blocks manage their own data-note-block-id from JSON payload.
    if (node.blockName === 'deeptutor-block') continue
    const id = blocks[i]?.id
    if (id) {
      dom.setAttribute('data-note-block-id', id)
    }
  }
}

function findOutmostIndex(muya: Muya, outMostBlock: MuyaOutmostChild | null | undefined): number {
  if (!outMostBlock) return -1
  return getOutmostChildren(muya).indexOf(outMostBlock)
}

function resolveCursorRect(fallbackEl?: HTMLElement | null): DOMRect {
  const sel = window.getSelection()
  if (sel && sel.rangeCount > 0) {
    const rect = sel.getRangeAt(0).getBoundingClientRect()
    if (rect.width || rect.height || rect.top || rect.left) {
      return rect
    }
    const startNode = sel.getRangeAt(0).startContainer
    const hostEl = startNode instanceof Element ? startNode : startNode.parentElement
    if (hostEl) return hostEl.getBoundingClientRect()
  }
  return fallbackEl?.getBoundingClientRect() || new DOMRect(0, 0, 0, 24)
}

function actionToMarkdownSnippet(action: MarkTextBlockAction): string {
  switch (action) {
    case 'heading-1':
      return '# '
    case 'heading-2':
      return '## '
    case 'heading-3':
      return '### '
    case 'bullet-list':
      return '- '
    case 'order-list':
      return '1. '
    case 'task-list':
      return '- [ ] '
    case 'block-quote':
      return '> '
    case 'code-block':
      return '```\n\n```'
    case 'math-block':
      return '$$\n\n$$'
    case 'mermaid':
      return '```mermaid\nflowchart TD\n  A[Start] --> B[End]\n```'
    case 'table':
      return '| Column 1 | Column 2 |\n| --- | --- |\n|  |  |'
    case 'thematic-break':
      return '---'
    case 'paragraph':
    default:
      return ''
  }
}

function validateRegexpQuery(query: string, isRegexp: boolean): string | null {
  if (!isRegexp || !query) return null
  try {
    // Validate user regex before running search so UI can surface invalid syntax.
    new RegExp(query)
    return null
  } catch (error) {
    return error instanceof Error ? error.message : 'Invalid regular expression'
  }
}

export const MarkTextEditor = forwardRef<MarkTextEditorHandle, MarkTextEditorProps>(
  function MarkTextEditor(
    {
      mode = 'notebook',
      embedded = false,
      value,
      markdown,
      blocks,
      language,
      readOnly = false,
      focusMode = false,
      typewriterMode = false,
      enableSearch = true,
      enableSourceMode = true,
      sourceMode: controlledSourceMode,
      autoFocus = false,
      placeholder,
      testId,
      ariaLabel,
      className = '',
      editorClassName = '',
      style,
      minHeight,
      maxHeight,
      onChange,
      onBlocksChange,
      onPortalSlotsChange,
      renderDeepTutorBlock,
      onSourceModeChange,
      onFocus,
      onBlur,
      onActiveBlockChange,
      onSelectionChange,
      onTriggerSlash,
      onCloseSlash,
      onTriggerPageLink,
      onClosePageLink,
      onTriggerMention,
      onCloseMention,
      onRequestAsk,
      onOpenLink,
      onUploadFiles,
      onSubmit,
      onCancel,
      onScroll,
    },
    ref
  ) {
    const initialMarkdown = useMemo(() => {
      if (typeof value === 'string') return value
      if (typeof markdown === 'string') return markdown
      if (blocks) return noteBlocksToMarkTextMarkdown(blocks)
      return ''
    }, [value, markdown, blocks])

    const initialBlocks = useMemo(() => {
      if (blocks) return blocks
      return markTextMarkdownToNoteBlocks(initialMarkdown)
    }, [blocks, initialMarkdown])

    const hostRef = useRef<HTMLDivElement>(null)
    const muyaRef = useRef<Muya | null>(null)
    const isComposingRef = useRef(false)
    const lastEmittedMarkdownRef = useRef(initialMarkdown)
    const blocksRef = useRef<NoteBlock[]>(initialBlocks)

    const [internalSourceMode, setInternalSourceMode] = useState(false)
    const isSourceMode =
      controlledSourceMode !== undefined ? controlledSourceMode : internalSourceMode
    const [sourceDraft, setSourceDraft] = useState(initialMarkdown)
    const [isEmpty, setIsEmpty] = useState(() => !initialMarkdown.trim())
    const isSourceModeRef = useRef(isSourceMode)
    isSourceModeRef.current = isSourceMode

    const [portalSlots, setPortalSlots] = useState<DeepTutorPortalSlot[]>([])

    const [searchOpen, setSearchOpen] = useState(false)
    const [searchShowReplace, setSearchShowReplace] = useState(false)
    const [searchFocusSignal, setSearchFocusSignal] = useState(0)
    const [searchQuery, setSearchQuery] = useState('')
    const [replaceValue, setReplaceValue] = useState('')
    const [isCaseSensitive, setIsCaseSensitive] = useState(false)
    const [isWholeWord, setIsWholeWord] = useState(false)
    const [isRegexp, setIsRegexp] = useState(false)
    const [currentMatchIndex, setCurrentMatchIndex] = useState(-1)
    const [totalMatches, setTotalMatches] = useState(0)
    const [regexError, setRegexError] = useState<string | null>(null)

    const callbacksRef = useRef({
      onChange,
      onBlocksChange,
      onPortalSlotsChange,
      onSourceModeChange,
      onFocus,
      onBlur,
      onActiveBlockChange,
      onSelectionChange,
      onTriggerSlash,
      onCloseSlash,
      onTriggerPageLink,
      onClosePageLink,
      onTriggerMention,
      onCloseMention,
      onRequestAsk,
      onOpenLink,
      onUploadFiles,
      onSubmit,
      onCancel,
    })
    callbacksRef.current = {
      onChange,
      onBlocksChange,
      onPortalSlotsChange,
      onSourceModeChange,
      onFocus,
      onBlur,
      onActiveBlockChange,
      onSelectionChange,
      onTriggerSlash,
      onCloseSlash,
      onTriggerPageLink,
      onClosePageLink,
      onTriggerMention,
      onCloseMention,
      onRequestAsk,
      onOpenLink,
      onUploadFiles,
      onSubmit,
      onCancel,
    }

    const typewriterRef = useRef(typewriterMode)
    typewriterRef.current = typewriterMode

    const modeRef = useRef(mode)
    modeRef.current = mode

    const getActiveBlock = useCallback((): MuyaContentBlock | null => {
      const muya = muyaRef.current
      if (!muya) return null
      const selection = muya.editor?.selection?.getSelection?.() as unknown as {
        anchorBlock?: MuyaContentBlock
      } | null
      return selection?.anchorBlock || null
    }, [])

    const getActiveBlockId = useCallback(
      (block?: MuyaContentBlock | null): string | null => {
        const muya = muyaRef.current
        const target = block || getActiveBlock()
        if (!muya || !target?.outMostBlock) return blocksRef.current[0]?.id || null
        const domId = target.outMostBlock.domNode?.getAttribute('data-note-block-id')
        if (domId) return domId
        const idx = findOutmostIndex(muya, target.outMostBlock)
        return idx >= 0 ? blocksRef.current[idx]?.id || null : blocksRef.current[0]?.id || null
      },
      [getActiveBlock]
    )

    const syncFromMuya = useCallback((rawMarkdown?: string) => {
      const muya = muyaRef.current
      if (!muya || isComposingRef.current) return
      const nextMd = rawMarkdown ?? muya.getMarkdown()
      lastEmittedMarkdownRef.current = nextMd
      setIsEmpty(!nextMd.trim())
      const nextBlocks = markTextMarkdownToNoteBlocks(nextMd, blocksRef.current)
      blocksRef.current = nextBlocks
      stampBlockIds(muya, nextBlocks)
      callbacksRef.current.onChange?.(nextMd, nextBlocks)
      callbacksRef.current.onBlocksChange?.(nextBlocks)
    }, [])

    const syncSearchStats = useCallback(() => {
      const searchMod = muyaRef.current?.editor?.searchModule
      if (!searchMod) {
        setCurrentMatchIndex(-1)
        setTotalMatches(0)
        return
      }
      setCurrentMatchIndex(searchMod.index ?? -1)
      setTotalMatches(searchMod.matches?.length ?? 0)
    }, [])

    const runSearch = useCallback(
      (
        nextQuery: string,
        opts: { caseSensitive: boolean; wholeWord: boolean; regexp: boolean }
      ) => {
        const err = validateRegexpQuery(nextQuery, opts.regexp)
        setRegexError(err)
        const muya = muyaRef.current
        if (!muya) return
        if (err) {
          muya.search('')
          setCurrentMatchIndex(-1)
          setTotalMatches(0)
          return
        }
        muya.search(nextQuery, {
          isCaseSensitive: opts.caseSensitive,
          isWholeWord: opts.wholeWord,
          isRegexp: opts.regexp,
        })
        syncSearchStats()
      },
      [syncSearchStats]
    )

    const openSearch = useCallback(
      (withReplace = false) => {
        if (!enableSearch) return
        const selected = window.getSelection()?.toString().trim() || ''
        setSearchOpen(true)
        setSearchShowReplace(withReplace && !readOnly)
        setSearchFocusSignal(n => n + 1)
        if (selected && !selected.includes('\n')) {
          setSearchQuery(selected)
          runSearch(selected, {
            caseSensitive: isCaseSensitive,
            wholeWord: isWholeWord,
            regexp: isRegexp,
          })
        } else if (searchQuery) {
          runSearch(searchQuery, {
            caseSensitive: isCaseSensitive,
            wholeWord: isWholeWord,
            regexp: isRegexp,
          })
        }
      },
      [enableSearch, isCaseSensitive, isRegexp, isWholeWord, readOnly, runSearch, searchQuery]
    )

    const closeSearch = useCallback(() => {
      setSearchOpen(false)
      setRegexError(null)
      if (muyaRef.current) {
        muyaRef.current.search('')
      }
      setCurrentMatchIndex(-1)
      setTotalMatches(0)
    }, [])

    const setSourceMode = useCallback(
      (next: boolean) => {
        if (!enableSourceMode && next) return
        if (next === isSourceModeRef.current) return

        const muya = muyaRef.current
        if (next) {
          const md = muya ? muya.getMarkdown() : lastEmittedMarkdownRef.current
          setSourceDraft(md)
          closeSearch()
          callbacksRef.current.onSelectionChange?.(null)
          callbacksRef.current.onCloseSlash?.()
          callbacksRef.current.onClosePageLink?.()
          callbacksRef.current.onCloseMention?.()
          setPortalSlots([])
          callbacksRef.current.onPortalSlotsChange?.([])
        } else if (muya) {
          const currentMuyaMd = muya.getMarkdown()
          if (sourceDraft !== currentMuyaMd) {
            lastEmittedMarkdownRef.current = sourceDraft
            muya.setContent(sourceDraft, true)
            const nextBlocks = markTextMarkdownToNoteBlocks(sourceDraft, blocksRef.current)
            blocksRef.current = nextBlocks
            requestAnimationFrame(() => {
              if (!muyaRef.current) return
              stampBlockIds(muyaRef.current, nextBlocks)
              const slots = muyaRef.current.getDeepTutorBlocks()
              setPortalSlots(slots)
              callbacksRef.current.onPortalSlotsChange?.(slots)
            })
          } else {
            const slots = muya.getDeepTutorBlocks()
            setPortalSlots(slots)
            callbacksRef.current.onPortalSlotsChange?.(slots)
            muya.focus()
          }
        }

        if (controlledSourceMode === undefined) {
          setInternalSourceMode(next)
        }
        callbacksRef.current.onSourceModeChange?.(next)
      },
      [closeSearch, controlledSourceMode, enableSourceMode, sourceDraft]
    )

    const toggleSourceMode = useCallback(
      (force?: boolean) => {
        const next = force !== undefined ? force : !isSourceModeRef.current
        setSourceMode(next)
      },
      [setSourceMode]
    )

    const replaceCurrentOutmostWithMarkdown = useCallback(
      (snippet: string) => {
        const muya = muyaRef.current
        if (!muya) return
        const active = getActiveBlock()
        const idx = Math.max(0, findOutmostIndex(muya, active?.outMostBlock))
        const nextBlocks = [...blocksRef.current]
        const replacement = markTextMarkdownToNoteBlocks(snippet)
        nextBlocks.splice(idx, 1, ...replacement)
        const mergedMd = noteBlocksToMarkTextMarkdown(nextBlocks)
        lastEmittedMarkdownRef.current = mergedMd
        muya.setContent(mergedMd, true)
        blocksRef.current = nextBlocks
        requestAnimationFrame(() => {
          if (!muyaRef.current) return
          stampBlockIds(muyaRef.current, nextBlocks)
          const nodes = getOutmostChildren(muyaRef.current)
          const targetNode = nodes[Math.min(idx, Math.max(0, nodes.length - 1))]
          const content = targetNode?.firstContentInDescendant?.()
          content?.setCursor(0, 0, true)
          syncFromMuya(mergedMd)
        })
      },
      [getActiveBlock, syncFromMuya]
    )

    useImperativeHandle(
      ref,
      () => ({
        focus: (position = 'end') => {
          const muya = muyaRef.current
          if (!muya) return
          const nodes = getOutmostChildren(muya)
          if (!nodes.length) {
            muya.focus()
            return
          }
          if (position === 'start') {
            const content = nodes[0]?.firstContentInDescendant?.()
            if (content) {
              content.setCursor(0, 0, true)
              return
            }
          } else {
            const content = nodes[nodes.length - 1]?.lastContentInDescendant?.()
            if (content) {
              const len = content.text?.length || 0
              content.setCursor(len, len, true)
              return
            }
          }
          muya.focus()
        },
        getMarkdown: () => {
          if (isSourceModeRef.current) return sourceDraft
          return muyaRef.current?.getMarkdown() ?? lastEmittedMarkdownRef.current
        },
        setMarkdown: (nextMarkdown, shouldFocus = false) => {
          lastEmittedMarkdownRef.current = nextMarkdown
          setIsEmpty(!nextMarkdown.trim())
          const nextBlocks = markTextMarkdownToNoteBlocks(nextMarkdown, blocksRef.current)
          blocksRef.current = nextBlocks
          if (isSourceModeRef.current) {
            setSourceDraft(nextMarkdown)
          }
          const muya = muyaRef.current
          if (muya) {
            muya.setContent(nextMarkdown, shouldFocus)
            requestAnimationFrame(() => {
              if (muyaRef.current) stampBlockIds(muyaRef.current, blocksRef.current)
            })
          }
        },
        getBlocks: () => blocksRef.current,
        format: type => {
          const active = getActiveBlock()
          if (!active || readOnly) return
          active.format(type)
          syncFromMuya()
        },
        setLink: href => {
          const active = getActiveBlock()
          if (!active || readOnly) return
          const cursor = active.getCursor?.()
          if (!cursor?.start || !cursor?.end) {
            active.format('link')
            return
          }
          const start = Math.min(cursor.start.offset, cursor.end.offset)
          const end = Math.max(cursor.start.offset, cursor.end.offset)
          const currentText = active.text || ''
          const selected = currentText.slice(start, end)
          const label = selected || href
          active.text = `${currentText.slice(0, start)}[${label}](${href})${currentText.slice(end)}`
          const afterOffset = start + label.length + href.length + 4
          active.setCursor(afterOffset, afterOffset, true)
          syncFromMuya()
        },
        transformBlock: action => {
          if (readOnly) return
          const active = getActiveBlock()
          if (!active) return
          const cleanCurrent = active.text.replace(/^[/、]\S*$/, '').trim()
          if (action === 'heading-1' || action === 'heading-2' || action === 'heading-3') {
            const level = action === 'heading-1' ? 1 : action === 'heading-2' ? 2 : 3
            replaceCurrentOutmostWithMarkdown(`${'#'.repeat(level)} ${cleanCurrent}`)
            return
          }
          if (action === 'paragraph') {
            replaceCurrentOutmostWithMarkdown(cleanCurrent)
            return
          }
          if (
            action === 'bullet-list' ||
            action === 'order-list' ||
            action === 'task-list' ||
            action === 'block-quote'
          ) {
            const prefix = actionToMarkdownSnippet(action)
            replaceCurrentOutmostWithMarkdown(`${prefix}${cleanCurrent}`)
            return
          }
          replaceCurrentOutmostWithMarkdown(actionToMarkdownSnippet(action))
        },
        consumeSlashTrigger: () => {
          const muya = muyaRef.current
          if (!muya) return null
          const active = getActiveBlock()
          const idx = Math.max(0, findOutmostIndex(muya, active?.outMostBlock))
          const all = blocksRef.current
          const anchorBlockId = all[idx]?.id || null
          const beforeBlocks = all.slice(0, idx)
          const afterBlocks = all.slice(idx + 1)
          const beforeMarkdown = noteBlocksToMarkTextMarkdown(beforeBlocks)
          const afterMarkdown = noteBlocksToMarkTextMarkdown(afterBlocks)
          return { beforeMarkdown, afterMarkdown, beforeBlocks, afterBlocks, anchorBlockId }
        },
        completePageLink: (title, href) => {
          const active = getActiveBlock()
          if (!active || readOnly) return
          const text = active.text || ''
          const cursorOffset = active.getCursor?.()?.end?.offset ?? text.length
          const before = text.slice(0, cursorOffset)
          const match = /\[\[([^\[\]]*)$/.exec(before)
          if (!match) {
            const insertion = `[${title}](${href}) `
            active.text = `${before}${insertion}${text.slice(cursorOffset)}`
            const pos = before.length + insertion.length
            active.setCursor(pos, pos, true)
          } else {
            const triggerStart = before.length - match[0].length
            const insertion = `[${title}](${href}) `
            active.text = `${before.slice(0, triggerStart)}${insertion}${text.slice(cursorOffset)}`
            const pos = triggerStart + insertion.length
            active.setCursor(pos, pos, true)
          }
          callbacksRef.current.onClosePageLink?.()
          syncFromMuya()
        },
        consumeAtTrigger: (replacement = '') => {
          const active = getActiveBlock()
          if (!active || readOnly) return
          const text = active.text || ''
          const cursorOffset = active.getCursor?.()?.end?.offset ?? text.length
          const before = text.slice(0, cursorOffset)
          const match = /(?:^|\s)(@[^\s]*)$/.exec(before)
          if (match) {
            const atStart = before.length - match[1].length
            active.text = `${before.slice(0, atStart)}${replacement}${text.slice(cursorOffset)}`
            const pos = atStart + replacement.length
            active.setCursor(pos, pos, true)
          } else if (replacement) {
            active.text = `${before}${replacement}${text.slice(cursorOffset)}`
            const pos = before.length + replacement.length
            active.setCursor(pos, pos, true)
          }
          callbacksRef.current.onCloseMention?.()
          syncFromMuya()
        },
        insertInlineText: snippet => {
          const active = getActiveBlock()
          if (!active || readOnly) return
          const cleanBefore = active.text || ''
          const replaced = /^[/、]\S*$/.test(cleanBefore)
            ? snippet
            : `${cleanBefore}${snippet}`
          active.text = replaced
          active.setCursor(replaced.length, replaced.length, true)
          syncFromMuya()
        },
        insertImageMarkdown: (alt, url) => {
          const active = getActiveBlock()
          const snippet = `![${alt}](${url})`
          if (!active || readOnly) {
            const appended = [lastEmittedMarkdownRef.current, snippet].filter(Boolean).join('\n\n')
            replaceCurrentOutmostWithMarkdown(appended)
            return
          }
          const idx = Math.max(0, findOutmostIndex(muyaRef.current!, active.outMostBlock))
          const current = blocksRef.current
          const cleanCur = active.text.replace(/^[/、]\S*$/, '').trim()
          if (!cleanCur) {
            replaceCurrentOutmostWithMarkdown(snippet)
          } else {
            const next = [...current]
            next.splice(idx + 1, 0, ...markTextMarkdownToNoteBlocks(snippet))
            const merged = noteBlocksToMarkTextMarkdown(next)
            lastEmittedMarkdownRef.current = merged
            muyaRef.current?.setContent(merged, true)
            blocksRef.current = next
            requestAnimationFrame(() => {
              if (muyaRef.current) stampBlockIds(muyaRef.current, next)
              syncFromMuya(merged)
            })
          }
        },
        replaceLinkText: (text, href) => {
          const active = getActiveBlock()
          if (!active) return
          active.text = `${active.text}[${text}](${href})`
          const len = active.text.length
          active.setCursor(len, len, true)
          syncFromMuya()
        },
        updateDeepTutorBlock: (blockId, payloadOrBlock, source = 'user') => {
          const muya = muyaRef.current
          if (!muya) return false
          return muya.updateDeepTutorBlock(
            blockId,
            payloadOrBlock as Record<string, unknown>,
            source
          )
        },
        getDeepTutorBlocks: () => muyaRef.current?.getDeepTutorBlocks() ?? [],
        openSearch,
        closeSearch,
        toggleSourceMode,
        undo: () => {
          muyaRef.current?.undo()
        },
        redo: () => {
          muyaRef.current?.redo()
        },
        getMuya: () => muyaRef.current,
      }),
      [
        closeSearch,
        getActiveBlock,
        openSearch,
        readOnly,
        replaceCurrentOutmostWithMarkdown,
        sourceDraft,
        syncFromMuya,
        toggleSourceMode,
      ]
    )

    useEffect(() => {
      const host = hostRef.current
      if (!host) return

      host.innerHTML = ''
      const mountTarget = document.createElement('div')
      host.appendChild(mountTarget)

      const startMarkdown = lastEmittedMarkdownRef.current
      const muya = new Muya(mountTarget, {
        markdown: startMarkdown,
        locale: resolveMuyaLocale(language),
        focusMode,
        math: true,
        footnote: mode !== 'compact',
        autoPairBracket: true,
        autoPairMarkdownSyntax: true,
        autoPairQuote: true,
        codeBlockLineNumbers: mode !== 'compact',
        spellcheckEnabled: false,
        hideQuickInsertHint: mode === 'compact',
        hideLinkPopup: false,
        plugins: resolvePluginsForMode(mode),
      })

      muya.init()
      muyaRef.current = muya
      stampBlockIds(muya, blocksRef.current)

      const initialSlots = muya.getDeepTutorBlocks()
      setPortalSlots(initialSlots)
      callbacksRef.current.onPortalSlotsChange?.(initialSlots)

      if (readOnly) {
        muya.domNode.setAttribute('contenteditable', 'false')
      }
      muya.domNode.setAttribute('role', 'textbox')
      muya.domNode.setAttribute('aria-multiline', 'true')
      if (testId) {
        muya.domNode.setAttribute('data-testid', testId)
      }
      if (ariaLabel) {
        muya.domNode.setAttribute('aria-label', ariaLabel)
      }

      if (autoFocus && !readOnly) {
        requestAnimationFrame(() => {
          muyaRef.current?.focus()
        })
      }

      const handlePortalChange = (slots: DeepTutorPortalSlot[]) => {
        if (isSourceModeRef.current) return
        setPortalSlots(slots)
        callbacksRef.current.onPortalSlotsChange?.(slots)
      }

      const handleCompositionStart = () => {
        isComposingRef.current = true
      }

      const handleCompositionEnd = () => {
        isComposingRef.current = false
        requestAnimationFrame(() => {
          if (!muyaRef.current) return
          syncFromMuya()
        })
      }

      const handleJsonChange = () => {
        if (isComposingRef.current) return
        syncFromMuya()
      }

      const handleContentChange = ({ block }: { block?: MuyaContentBlock }) => {
        if (!block || isComposingRef.current || readOnly) return
        const text = block.text || ''
        const blockId = getActiveBlockId(block)

        // `/` or `、` slash quick-insert trigger on paragraph lines
        if (block.blockName === 'paragraph.content') {
          const slashMatch = /^([/、])(\S*)$/.exec(text)
          if (slashMatch) {
            callbacksRef.current.onTriggerSlash?.({
              blockId,
              query: slashMatch[2] || '',
              triggerChar: slashMatch[1] as '/' | '、',
              rect: resolveCursorRect(block.domNode),
            })
            return
          }
        }
        callbacksRef.current.onCloseSlash?.()

        // `[[` page link trigger before caret
        const offset = block.getCursor?.()?.end?.offset ?? text.length
        const beforeCursor = text.slice(0, offset)
        const linkMatch = /\[\[([^\[\]\n]*)$/.exec(beforeCursor)
        if (linkMatch) {
          callbacksRef.current.onCloseMention?.()
          callbacksRef.current.onTriggerPageLink?.({
            blockId,
            query: linkMatch[1] || '',
            rect: resolveCursorRect(block.domNode),
          })
          return
        }
        callbacksRef.current.onClosePageLink?.()

        // `@` mention trigger before caret
        const mentionMatch = /(?:^|\s)@([^\s\n]*)$/.exec(beforeCursor)
        if (mentionMatch) {
          callbacksRef.current.onTriggerMention?.({
            blockId,
            query: mentionMatch[1] || '',
            rect: resolveCursorRect(block.domNode),
          })
        } else {
          callbacksRef.current.onCloseMention?.()
        }
      }

      const handleSelectionChange = (payload: {
        isCollapsed?: boolean
        isSelectionInSameBlock?: boolean
        anchorBlock?: MuyaContentBlock | null
      }) => {
        const domSel = window.getSelection()
        const selectedText = domSel?.toString().trim() || ''
        const active = payload.anchorBlock || getActiveBlock()
        const activeBlockId = getActiveBlockId(active)
        callbacksRef.current.onActiveBlockChange?.(activeBlockId)

        if (typewriterRef.current && payload?.isCollapsed && payload.anchorBlock?.domNode) {
          payload.anchorBlock.domNode.scrollIntoView({
            block: 'center',
            behavior: 'smooth',
          })
        }

        if (!selectedText || payload?.isCollapsed || readOnly) {
          callbacksRef.current.onSelectionChange?.(null)
          return
        }

        const range = domSel && domSel.rangeCount > 0 ? domSel.getRangeAt(0) : null
        const rect = range?.getBoundingClientRect()
        if (!rect || (!rect.width && !rect.height)) {
          callbacksRef.current.onSelectionChange?.(null)
          return
        }

        const formatData = (active?.getFormatsInRange?.()?.formats || []) as {
          type: string
          tag?: string
          attr?: { href?: string }
        }[]
        const formatNames = formatData.map(item =>
          item.type === 'html_tag' && item.tag ? item.tag : item.type
        )
        const linkEntry = formatData.find(item => item.type === 'link')

        callbacksRef.current.onSelectionChange?.({
          blockId: activeBlockId,
          text: selectedText,
          rect,
          formats: formatNames,
          isLink: Boolean(linkEntry),
          linkHref: linkEntry?.attr?.href || '',
        })
      }

      const handleFocus = () => {
        callbacksRef.current.onFocus?.()
      }

      const handleBlur = () => {
        callbacksRef.current.onBlur?.()
      }

      const handleKeyDown = (event: KeyboardEvent) => {
        if (event.isComposing || event.keyCode === 229 || isComposingRef.current) {
          return
        }

        const hasModifier = event.ctrlKey || event.metaKey
        const keyLower = event.key.toLowerCase()

        if (hasModifier && !event.altKey && keyLower === 'f' && enableSearch) {
          event.preventDefault()
          event.stopPropagation()
          openSearch(false)
          return
        }

        if (hasModifier && !event.altKey && keyLower === 'h' && enableSearch && !readOnly) {
          event.preventDefault()
          event.stopPropagation()
          openSearch(true)
          return
        }

        if (hasModifier && !event.altKey && event.key === '/' && enableSourceMode) {
          event.preventDefault()
          event.stopPropagation()
          toggleSourceMode()
          return
        }

        if (modeRef.current === 'compact') {
          if (hasModifier && event.key === 'Enter') {
            event.preventDefault()
            event.stopPropagation()
            callbacksRef.current.onSubmit?.()
            return
          }
          if (event.key === 'Escape') {
            event.preventDefault()
            event.stopPropagation()
            callbacksRef.current.onCancel?.()
            return
          }
        }

        if (readOnly) return

        // Empty-line Space triggers Ask Dito
        if (
          event.key === ' ' &&
          !event.shiftKey &&
          !event.ctrlKey &&
          !event.altKey &&
          !event.metaKey
        ) {
          const active = getActiveBlock()
          if (active?.blockName === 'paragraph.content' && active.text === '') {
            event.preventDefault()
            event.stopPropagation()
            const idx = Math.max(0, findOutmostIndex(muya, active.outMostBlock))
            const before = blocksRef.current
              .slice(0, idx)
              .map(block => blockPreview(block))
              .join('\n\n')
            callbacksRef.current.onRequestAsk?.({
              blockId: getActiveBlockId(active),
              anchorRect: resolveCursorRect(active.domNode),
              before,
            })
          }
        }
      }

      const handleClick = (event: MouseEvent) => {
        const target = event.target as HTMLElement | null
        const linkEl = target?.closest<HTMLElement>('a.mu-inline-rule, span.mu-link, a[href]')
        if (!linkEl) return
        const href =
          linkEl.getAttribute('href') ||
          linkEl.getAttribute('data-href') ||
          linkEl.dataset?.raw?.match(/\]\(([^)\s]+)/)?.[1]
        if (!href) return
        if (href.startsWith('/co-writer/')) {
          event.preventDefault()
          event.stopPropagation()
          callbacksRef.current.onOpenLink?.(href)
        }
      }

      const handlePaste = (event: ClipboardEvent) => {
        if (readOnly) return
        const files = Array.from(event.clipboardData?.files || [])
        if (!files.length) return
        event.preventDefault()
        event.stopPropagation()
        callbacksRef.current.onUploadFiles?.(files, getActiveBlockId())
      }

      const handleDrop = (event: DragEvent) => {
        if (readOnly) return
        const files = Array.from(event.dataTransfer?.files || [])
        if (!files.length) return
        event.preventDefault()
        event.stopPropagation()
        callbacksRef.current.onUploadFiles?.(files, getActiveBlockId())
      }

      muya.on('deeptutor-blocks-change', handlePortalChange)
      muya.on('json-change', handleJsonChange)
      muya.on('content-change', handleContentChange)
      muya.on('selection-change', handleSelectionChange)
      muya.on('focus', handleFocus)
      muya.on('blur', handleBlur)

      const dom = muya.domNode
      dom.addEventListener('compositionstart', handleCompositionStart)
      dom.addEventListener('compositionend', handleCompositionEnd)
      dom.addEventListener('keydown', handleKeyDown, true)
      dom.addEventListener('click', handleClick)
      dom.addEventListener('paste', handlePaste)
      dom.addEventListener('drop', handleDrop)

      return () => {
        muya.off('deeptutor-blocks-change', handlePortalChange)
        muya.off('json-change', handleJsonChange)
        muya.off('content-change', handleContentChange)
        muya.off('selection-change', handleSelectionChange)
        muya.off('focus', handleFocus)
        muya.off('blur', handleBlur)

        dom.removeEventListener('compositionstart', handleCompositionStart)
        dom.removeEventListener('compositionend', handleCompositionEnd)
        dom.removeEventListener('keydown', handleKeyDown, true)
        dom.removeEventListener('click', handleClick)
        dom.removeEventListener('paste', handlePaste)
        dom.removeEventListener('drop', handleDrop)

        muya.destroy()
        muyaRef.current = null
        setPortalSlots([])
        host.innerHTML = ''
      }
      // Mount once per mode/readOnly lifecycle; other prop updates sync cleanly below.
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [mode, readOnly])

    useEffect(() => {
      const muya = muyaRef.current
      if (!muya) return
      muya.locale(resolveMuyaLocale(language))
    }, [language])

    useEffect(() => {
      const muya = muyaRef.current
      if (!muya) return
      muya.options.focusMode = focusMode
    }, [focusMode])

    useEffect(() => {
      const dom = muyaRef.current?.domNode
      if (!dom) return
      if (testId) dom.setAttribute('data-testid', testId)
      else dom.removeAttribute('data-testid')
      if (ariaLabel) dom.setAttribute('aria-label', ariaLabel)
      else dom.removeAttribute('aria-label')
    }, [testId, ariaLabel])

    useEffect(() => {
      const muya = muyaRef.current
      if (!muya || isComposingRef.current) return
      const externalMd =
        typeof value === 'string'
          ? value
          : typeof markdown === 'string'
            ? markdown
            : blocks
              ? noteBlocksToMarkTextMarkdown(blocks)
              : null

      if (externalMd === null) return
      if (externalMd === lastEmittedMarkdownRef.current) {
        if (blocks) {
          blocksRef.current = blocks
          requestAnimationFrame(() => {
            if (muyaRef.current) stampBlockIds(muyaRef.current, blocksRef.current)
          })
        }
        return
      }

      lastEmittedMarkdownRef.current = externalMd
      const nextBlocks = blocks ?? markTextMarkdownToNoteBlocks(externalMd, blocksRef.current)
      blocksRef.current = nextBlocks

      if (isSourceModeRef.current) {
        setSourceDraft(externalMd)
      } else {
        muya.setContent(externalMd, false)
        requestAnimationFrame(() => {
          if (muyaRef.current) stampBlockIds(muyaRef.current, blocksRef.current)
        })
      }
    }, [value, markdown, blocks])

    const handleSourceDraftChange = useCallback((nextMd: string) => {
      setSourceDraft(nextMd)
      setIsEmpty(!nextMd.trim())
      lastEmittedMarkdownRef.current = nextMd
      const nextBlocks = markTextMarkdownToNoteBlocks(nextMd, blocksRef.current)
      blocksRef.current = nextBlocks
      callbacksRef.current.onChange?.(nextMd, nextBlocks)
      callbacksRef.current.onBlocksChange?.(nextBlocks)
    }, [])

    const handleSourceShortcutKeyDown = useCallback(
      (event: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
        if (modeRef.current !== 'compact') return false
        const hasModifier = event.ctrlKey || event.metaKey
        if (hasModifier && event.key === 'Enter') {
          event.preventDefault()
          callbacksRef.current.onSubmit?.()
          return true
        }
        if (event.key === 'Escape') {
          event.preventDefault()
          callbacksRef.current.onCancel?.()
          return true
        }
        return false
      },
      []
    )

    const handleEmptyCanvasClick = useCallback(
      (event: React.MouseEvent<HTMLDivElement>) => {
        if (readOnly || isSourceModeRef.current) return
        const muya = muyaRef.current
        if (!muya) return
        const target = event.target as HTMLElement | null
        const clickedHost = event.target === event.currentTarget
        const clickedContainer = target === muya.editor?.scrollPage?.domNode
        if (!clickedHost && !clickedContainer) return

        const nodes = getOutmostChildren(muya)
        const lastContent = nodes[nodes.length - 1]?.lastContentInDescendant?.()
        if (lastContent) {
          const len = lastContent.text?.length || 0
          lastContent.setCursor(len, len, true)
        } else {
          muya.focus()
        }
      },
      [readOnly]
    )

    const controlledEmpty =
      typeof value === 'string'
        ? !value.trim()
        : typeof markdown === 'string'
          ? !markdown.trim()
          : blocks
            ? !blocks.some(
                b =>
                  b.type !== 'paragraph' ||
                  (typeof b.content === 'string' && b.content.trim().length > 0) ||
                  (Array.isArray(b.content) && b.content.length > 0) ||
                  (Array.isArray(b.children) && b.children.length > 0)
              )
            : null
    const effectiveIsEmpty = controlledEmpty ?? isEmpty

    const shellStyle = useMemo(() => {
      const next: CSSProperties & Record<string, string | number | undefined> = {
        ...style,
      }
      if (minHeight !== undefined) {
        next['--dt-marktext-min-height'] =
          typeof minHeight === 'number' ? `${minHeight}px` : minHeight
      }
      if (maxHeight !== undefined) {
        next['--dt-marktext-max-height'] =
          typeof maxHeight === 'number' ? `${maxHeight}px` : maxHeight
      }
      return Object.keys(next).length ? next : undefined
    }, [style, minHeight, maxHeight])

    return (
      <div
        className={`dt-marktext-shell ${className}`.trim()}
        style={shellStyle}
        data-mode={mode}
        data-embedded={embedded ? 'true' : undefined}
        data-focus-mode={focusMode ? 'true' : undefined}
        data-source-mode={isSourceMode ? 'true' : undefined}
        data-read-only={readOnly ? 'true' : undefined}
        data-empty={effectiveIsEmpty ? 'true' : undefined}
        data-has-placeholder={placeholder ? 'true' : undefined}
        onScroll={onScroll}
        onKeyDown={event => {
          if (event.nativeEvent.isComposing || isComposingRef.current) return
          const hasModifier = event.ctrlKey || event.metaKey
          const keyLower = event.key.toLowerCase()
          if (hasModifier && !event.altKey && keyLower === 'f' && enableSearch && !isSourceMode) {
            event.preventDefault()
            event.stopPropagation()
            openSearch(false)
          } else if (
            hasModifier &&
            !event.altKey &&
            keyLower === 'h' &&
            enableSearch &&
            !readOnly &&
            !isSourceMode
          ) {
            event.preventDefault()
            event.stopPropagation()
            openSearch(true)
          } else if (hasModifier && !event.altKey && event.key === '/' && enableSourceMode) {
            event.preventDefault()
            event.stopPropagation()
            toggleSourceMode()
          }
        }}
      >
        {enableSearch && !isSourceMode && (
          <MarkTextSearchBar
            open={searchOpen}
            showReplace={searchShowReplace}
            query={searchQuery}
            replacement={replaceValue}
            isCaseSensitive={isCaseSensitive}
            isWholeWord={isWholeWord}
            isRegexp={isRegexp}
            currentMatchIndex={currentMatchIndex}
            totalMatches={totalMatches}
            regexError={regexError}
            readOnly={readOnly}
            focusSignal={searchFocusSignal}
            onQueryChange={nextQuery => {
              setSearchQuery(nextQuery)
              runSearch(nextQuery, {
                caseSensitive: isCaseSensitive,
                wholeWord: isWholeWord,
                regexp: isRegexp,
              })
            }}
            onReplacementChange={setReplaceValue}
            onToggleReplace={() => setSearchShowReplace(prev => !prev)}
            onToggleCaseSensitive={() => {
              const next = !isCaseSensitive
              setIsCaseSensitive(next)
              runSearch(searchQuery, {
                caseSensitive: next,
                wholeWord: isWholeWord,
                regexp: isRegexp,
              })
            }}
            onToggleWholeWord={() => {
              const next = !isWholeWord
              setIsWholeWord(next)
              runSearch(searchQuery, {
                caseSensitive: isCaseSensitive,
                wholeWord: next,
                regexp: isRegexp,
              })
            }}
            onToggleRegexp={() => {
              const next = !isRegexp
              setIsRegexp(next)
              runSearch(searchQuery, {
                caseSensitive: isCaseSensitive,
                wholeWord: isWholeWord,
                regexp: next,
              })
            }}
            onFindNext={() => {
              muyaRef.current?.find('next')
              syncSearchStats()
            }}
            onFindPrevious={() => {
              muyaRef.current?.find('previous')
              syncSearchStats()
            }}
            onReplaceOne={() => {
              if (readOnly || !muyaRef.current) return
              muyaRef.current.replace(replaceValue, {
                isSingle: true,
                isRegexp,
                isCaseSensitive,
                isWholeWord,
              } as { isSingle: boolean; isRegexp: boolean })
              syncFromMuya()
              syncSearchStats()
            }}
            onReplaceAll={() => {
              if (readOnly || !muyaRef.current) return
              muyaRef.current.replace(replaceValue, {
                isSingle: false,
                isRegexp,
                isCaseSensitive,
                isWholeWord,
              } as { isSingle: boolean; isRegexp: boolean })
              syncFromMuya()
              syncSearchStats()
            }}
            onClose={closeSearch}
          />
        )}

        {isSourceMode && (
          <MarkTextSourceView
            value={sourceDraft}
            readOnly={readOnly}
            autoFocus
            placeholder={placeholder}
            testId={testId}
            ariaLabel={ariaLabel}
            onChange={handleSourceDraftChange}
            onExitSourceMode={() => setSourceMode(false)}
            onShortcutKeyDown={handleSourceShortcutKeyDown}
          />
        )}

        <div
          className="dt-marktext-editor-wrap"
          style={isSourceMode ? { display: 'none' } : undefined}
        >
          {placeholder && effectiveIsEmpty && (
            <div className="dt-marktext-placeholder" aria-hidden>
              {placeholder}
            </div>
          )}
          <div
            ref={hostRef}
            className={`dt-marktext-editor-host ${editorClassName}`.trim()}
            onClick={handleEmptyCanvasClick}
          />
        </div>

        {!isSourceMode &&
          renderDeepTutorBlock &&
          portalSlots.map(slot =>
            slot.domNode ? createPortal(renderDeepTutorBlock(slot), slot.domNode, slot.portalId) : null
          )}
      </div>
    )
  }
)

export default MarkTextEditor
