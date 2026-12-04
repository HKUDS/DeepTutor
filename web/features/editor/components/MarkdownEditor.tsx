'use client'

import 'katex/dist/katex.min.css'
import './editor.css'

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react'
import { createPortal } from 'react-dom'
import { closeBrackets, closeBracketsKeymap } from '@codemirror/autocomplete'
import { defaultKeymap, history, historyKeymap, indentWithTab, redo, selectAll, undo } from '@codemirror/commands'
import { json } from '@codemirror/lang-json'
import { javascript } from '@codemirror/lang-javascript'
import { markdown, markdownLanguage } from '@codemirror/lang-markdown'
import { python } from '@codemirror/lang-python'
import {
  codeFolding,
  foldEffect,
  foldedRanges,
  foldGutter,
  foldKeymap,
  LanguageDescription,
  unfoldEffect,
} from '@codemirror/language'
import { Compartment, EditorSelection, EditorState } from '@codemirror/state'
import {
  EditorView,
  drawSelection,
  dropCursor,
  keymap,
  lineNumbers,
  placeholder as cmPlaceholder,
} from '@codemirror/view'
import type { NoteBlock } from '@/lib/notes-api'
import { safeNoteUrl } from '../../notes/model/urls'
import {
  blockTrackerField,
  getBlockIdAtPos,
  getSpanForBlockId,
  seedBlocksEffect,
} from '../cm/block-tracker'
import {
  applyLink,
  bracketAndWrapExtension,
  completePageLinkInView,
  consumeAtTriggerInView,
  createMarkdownKeymap,
  getActiveBlockKind,
  getActiveInlineFormats,
  getCaretRect,
  getHeadingSectionRange,
  getLinkAtPos,
  getSelectionInfoFromView,
  insertImageMarkdownInView,
  insertInlineTextInView,
  toggleInlineFormat,
  transformActiveBlock,
  type HeadingSectionInfo,
} from '../cm/brackets-and-commands'
import {
  deepTutorBlocksField,
  getDeepTutorPortalSlots,
  setDeepTutorLiveModeEffect,
  updateDeepTutorBlockInView,
} from '../cm/deeptutor-blocks'
import {
  livePreviewBlockField,
  livePreviewInlinePlugin,
  markdownFoldService,
  mouseSelectingField,
  mouseSelectionTracker,
  setMouseSelectingEffect,
} from '../cm/live-preview'
import {
  applySearchQuery,
  runFindNext,
  runFindPrevious,
  runReplaceAll,
  runReplaceNext,
  searchExtension,
} from '../cm/search-bridge'
import { editorThemeExtension } from '../cm/theme'
import { markdownToNoteBlocks, noteBlocksToMarkdown } from '../model/document-bridge'
import type {
  DeepTutorPortalSlot,
  MarkdownEditorHandle,
  MarkdownEditorProps,
} from '../model/types'
import {
  EditorContextMenu,
  type EditorContextMenuSnapshot,
} from './EditorContextMenu'
import { SearchBar } from './SearchBar'
import { SourceModeHeader } from './SourceModeHeader'

export type {
  DeepTutorPortalSlot,
  EditorBlockAction,
  EditorContextMenuContext,
  EditorContextMenuExtras,
  EditorFormatType,
  EditorMode,
  EditorSelectionInfo,
  MarkdownEditorHandle,
  MarkdownEditorProps,
} from '../model/types'

const CODE_LANGUAGES = [
  LanguageDescription.of({
    name: 'javascript',
    alias: ['js', 'jsx', 'ts', 'tsx', 'typescript'],
    load: async () => javascript({ jsx: true, typescript: true }),
  }),
  LanguageDescription.of({
    name: 'python',
    alias: ['py'],
    load: async () => python(),
  }),
  LanguageDescription.of({
    name: 'json',
    load: async () => json(),
  }),
]

function areBlockSignaturesEqual(a: NoteBlock[], b: NoteBlock[]): boolean {
  if (a === b) return true
  if (a.length !== b.length) return false
  for (let i = 0; i < a.length; i += 1) {
    const ba = a[i]
    const bb = b[i]
    if (ba.id !== bb.id || ba.type !== bb.type) return false
    if (JSON.stringify(ba.props ?? {}) !== JSON.stringify(bb.props ?? {})) return false
  }
  return true
}

export const MarkdownEditor = forwardRef<MarkdownEditorHandle, MarkdownEditorProps>(
  function MarkdownEditor(
    {
      mode = 'notebook',
      embedded = false,
      value,
      markdown: markdownProp,
      blocks,
      readOnly = false,
      focusMode = false,
      typewriterMode = false,
      enableSearch = true,
      enableSourceMode = true,
      enableContextMenu = true,
      contextMenuExtras,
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
      if (typeof markdownProp === 'string') return markdownProp
      if (blocks) return noteBlocksToMarkdown(blocks)
      return ''
    }, [value, markdownProp, blocks])

    const initialBlocks = useMemo(() => {
      if (blocks) return blocks
      return markdownToNoteBlocks(initialMarkdown)
    }, [blocks, initialMarkdown])

    const hostRef = useRef<HTMLDivElement>(null)
    const viewRef = useRef<EditorView | null>(null)
    const lastEmittedMarkdownRef = useRef(initialMarkdown)
    const blocksRef = useRef<NoteBlock[]>(initialBlocks)
    const suppressEmitRef = useRef(false)

    const [internalSourceMode, setInternalSourceMode] = useState(false)
    const isSourceMode =
      controlledSourceMode !== undefined ? controlledSourceMode : internalSourceMode
    const isSourceModeRef = useRef(isSourceMode)
    isSourceModeRef.current = isSourceMode

    const [docStats, setDocStats] = useState(() => ({
      lines: Math.max(1, initialMarkdown.split('\n').length),
      chars: initialMarkdown.length,
    }))
    const [portalSlots, setPortalSlots] = useState<DeepTutorPortalSlot[]>([])
    const [contextMenu, setContextMenu] = useState<EditorContextMenuSnapshot | null>(null)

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

    const livePreviewCompartmentRef = useRef(new Compartment())
    const readOnlyCompartmentRef = useRef(new Compartment())
    const placeholderCompartmentRef = useRef(new Compartment())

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

    const enableContextMenuRef = useRef(enableContextMenu)
    enableContextMenuRef.current = enableContextMenu

    const openLinkHref = useCallback((rawHref: string) => {
      const clean = safeNoteUrl(rawHref) || rawHref
      if (clean.startsWith('/co-writer/')) {
        callbacksRef.current.onOpenLink?.(clean)
        return
      }
      if (/^(?:https?:\/\/|mailto:)/i.test(clean) && typeof window !== 'undefined') {
        window.open(clean, '_blank', 'noopener,noreferrer')
        return
      }
      callbacksRef.current.onOpenLink?.(clean)
    }, [])

    const syncStatsFromResult = useCallback(
      (res: { currentMatchIndex: number; totalMatches: number; regexError: string | null }) => {
        setCurrentMatchIndex(res.currentMatchIndex)
        setTotalMatches(res.totalMatches)
        setRegexError(res.regexError)
      },
      []
    )

    const runSearch = useCallback(
      (
        nextQuery: string,
        opts: { caseSensitive: boolean; wholeWord: boolean; regexp: boolean },
        nextReplace = replaceValue
      ) => {
        const view = viewRef.current
        if (!view) return
        const stats = applySearchQuery(view, {
          search: nextQuery,
          replace: nextReplace,
          caseSensitive: opts.caseSensitive,
          wholeWord: opts.wholeWord,
          regexp: opts.regexp,
        })
        syncStatsFromResult(stats)
      },
      [replaceValue, syncStatsFromResult]
    )

    const openSearch = useCallback(
      (withReplace = false) => {
        if (!enableSearch) return
        const view = viewRef.current
        const sel = view?.state.selection.main
        const selected =
          view && sel && !sel.empty
            ? view.state.doc.sliceString(sel.from, sel.to).trim()
            : ''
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
      if (viewRef.current) {
        applySearchQuery(viewRef.current, {
          search: '',
          replace: replaceValue,
          caseSensitive: isCaseSensitive,
          wholeWord: isWholeWord,
          regexp: isRegexp,
        })
        viewRef.current.focus()
      }
      setCurrentMatchIndex(-1)
      setTotalMatches(0)
    }, [isCaseSensitive, isRegexp, isWholeWord, replaceValue])

    const applySourceModeToView = useCallback((view: EditorView, nextSource: boolean) => {
      view.dispatch({
        effects: [
          livePreviewCompartmentRef.current.reconfigure(
            nextSource ? [lineNumbers()] : [livePreviewBlockField, livePreviewInlinePlugin]
          ),
          setDeepTutorLiveModeEffect.of(!nextSource),
        ],
      })
      const slots = getDeepTutorPortalSlots(view.state)
      setPortalSlots(slots)
      callbacksRef.current.onPortalSlotsChange?.(slots)
    }, [])

    const setSourceMode = useCallback(
      (next: boolean) => {
        if (!enableSourceMode && next) return
        if (next === isSourceModeRef.current) return

        if (next) {
          callbacksRef.current.onSelectionChange?.(null)
          callbacksRef.current.onCloseSlash?.()
          callbacksRef.current.onClosePageLink?.()
          callbacksRef.current.onCloseMention?.()
        }

        if (controlledSourceMode === undefined) {
          setInternalSourceMode(next)
        }
        isSourceModeRef.current = next
        if (viewRef.current) {
          applySourceModeToView(viewRef.current, next)
          viewRef.current.focus()
        }
        callbacksRef.current.onSourceModeChange?.(next)
      },
      [applySourceModeToView, controlledSourceMode, enableSourceMode]
    )

    const toggleSourceMode = useCallback(
      (force?: boolean) => {
        const next = force !== undefined ? force : !isSourceModeRef.current
        setSourceMode(next)
      },
      [setSourceMode]
    )

    useImperativeHandle(
      ref,
      () => ({
        focus: (position = 'end') => {
          const view = viewRef.current
          if (!view) return
          const pos = position === 'start' ? 0 : view.state.doc.length
          view.dispatch({
            selection: EditorSelection.cursor(pos),
            scrollIntoView: true,
          })
          view.focus()
        },
        getMarkdown: () =>
          viewRef.current?.state.doc.toString() ?? lastEmittedMarkdownRef.current,
        setMarkdown: (nextMarkdown, shouldFocus = false) => {
          lastEmittedMarkdownRef.current = nextMarkdown
          const nextBlocks = markdownToNoteBlocks(nextMarkdown, blocksRef.current)
          blocksRef.current = nextBlocks
          const view = viewRef.current
          if (view) {
            suppressEmitRef.current = true
            view.dispatch({
              changes: { from: 0, to: view.state.doc.length, insert: nextMarkdown },
              effects: seedBlocksEffect.of(nextBlocks),
            })
            suppressEmitRef.current = false
            const slots = getDeepTutorPortalSlots(view.state)
            setPortalSlots(slots)
            callbacksRef.current.onPortalSlotsChange?.(slots)
            setDocStats({
              lines: view.state.doc.lines,
              chars: view.state.doc.length,
            })
            if (shouldFocus) view.focus()
          }
        },
        getBlocks: () => blocksRef.current,
        format: type => {
          if (viewRef.current) toggleInlineFormat(viewRef.current, type)
        },
        setLink: href => {
          if (viewRef.current) applyLink(viewRef.current, href)
        },
        transformBlock: action => {
          if (viewRef.current) transformActiveBlock(viewRef.current, action)
        },
        consumeSlashTrigger: () => {
          const view = viewRef.current
          if (!view) return null
          const head = view.state.selection.main.head
          const activeId = getBlockIdAtPos(view.state, head)
          const all = blocksRef.current
          const idx = activeId ? all.findIndex(b => b.id === activeId) : 0
          const safeIdx = idx >= 0 ? idx : 0
          const beforeBlocks = all.slice(0, safeIdx)
          const afterBlocks = all.slice(safeIdx + 1)
          return {
            beforeMarkdown: noteBlocksToMarkdown(beforeBlocks),
            afterMarkdown: noteBlocksToMarkdown(afterBlocks),
            beforeBlocks,
            afterBlocks,
            anchorBlockId: all[safeIdx]?.id ?? null,
          }
        },
        completePageLink: (title, href) => {
          if (viewRef.current) completePageLinkInView(viewRef.current, title, href)
          callbacksRef.current.onClosePageLink?.()
        },
        consumeAtTrigger: (replacement = '') => {
          if (viewRef.current) consumeAtTriggerInView(viewRef.current, replacement)
          callbacksRef.current.onCloseMention?.()
        },
        insertInlineText: text => {
          if (viewRef.current) insertInlineTextInView(viewRef.current, text)
        },
        insertImageMarkdown: (alt, url) => {
          if (viewRef.current) insertImageMarkdownInView(viewRef.current, alt, url)
        },
        replaceLinkText: (text, href) => {
          if (viewRef.current) insertInlineTextInView(viewRef.current, `[${text}](${href})`)
        },
        replaceRange: (from, to, replacement) => {
          const view = viewRef.current
          if (!view || view.state.readOnly) return false
          const safeFrom = Math.max(0, Math.min(from, view.state.doc.length))
          const safeTo = Math.max(safeFrom, Math.min(to, view.state.doc.length))
          view.dispatch({
            changes: { from: safeFrom, to: safeTo, insert: replacement },
            selection: EditorSelection.range(safeFrom, safeFrom + replacement.length),
          })
          view.focus()
          return true
        },
        hasActiveSelection: () => Boolean(viewRef.current?.hasFocus),
        focusBlock: blockId => {
          const view = viewRef.current
          if (!view) return false
          const span = getSpanForBlockId(view.state, blockId)
          if (!span) return false
          const line = view.state.doc.line(
            Math.max(1, Math.min(view.state.doc.lines, span.fromLine))
          )
          view.dispatch({
            selection: EditorSelection.cursor(line.from),
            scrollIntoView: true,
          })
          view.focus()
          return true
        },
        getLineYs: () => {
          const view = viewRef.current
          const result = new Map<number, number>()
          if (!view) return result
          const lines = view.state.doc.lines
          for (let ln = 1; ln <= lines; ln += 1) {
            const line = view.state.doc.line(ln)
            const block = view.lineBlockAt(line.from)
            result.set(ln, block.top)
          }
          return result
        },
        updateDeepTutorBlock: (blockId, payloadOrBlock) => {
          if (!viewRef.current) return false
          return updateDeepTutorBlockInView(viewRef.current, blockId, payloadOrBlock)
        },
        getDeepTutorBlocks: () =>
          viewRef.current ? getDeepTutorPortalSlots(viewRef.current.state) : [],
        openSearch,
        closeSearch,
        toggleSourceMode,
        undo: () => {
          if (viewRef.current) undo(viewRef.current)
        },
        redo: () => {
          if (viewRef.current) redo(viewRef.current)
        },
      }),
      [closeSearch, openSearch, toggleSourceMode]
    )

    useEffect(() => {
      const host = hostRef.current
      if (!host) return
      host.innerHTML = ''

      const startMd = lastEmittedMarkdownRef.current

      const detectTriggers = (view: EditorView) => {
        if (view.composing || view.state.readOnly || isSourceModeRef.current) return
        const head = view.state.selection.main.head
        const line = view.state.doc.lineAt(head)
        const text = line.text
        const blockId = getBlockIdAtPos(view.state, head)

        // `/` or `、` at start of line
        const slashMatch = /^([/、])(\S*)$/.exec(text)
        if (slashMatch) {
          callbacksRef.current.onTriggerSlash?.({
            blockId,
            query: slashMatch[2] || '',
            triggerChar: slashMatch[1] as '/' | '、',
            rect: getCaretRect(view, head),
          })
          return
        }
        callbacksRef.current.onCloseSlash?.()

        const beforeCursor = text.slice(0, head - line.from)
        const linkMatch = /\[\[([^\[\]\n]*)$/.exec(beforeCursor)
        if (linkMatch) {
          callbacksRef.current.onCloseMention?.()
          callbacksRef.current.onTriggerPageLink?.({
            blockId,
            query: linkMatch[1] || '',
            rect: getCaretRect(view, head),
          })
          return
        }
        callbacksRef.current.onClosePageLink?.()

        const mentionMatch = /(?:^|\s)@([^\s\n]*)$/.exec(beforeCursor)
        if (mentionMatch) {
          callbacksRef.current.onTriggerMention?.({
            blockId,
            query: mentionMatch[1] || '',
            rect: getCaretRect(view, head),
          })
        } else {
          callbacksRef.current.onCloseMention?.()
        }
      }

      const updateListener = EditorView.updateListener.of(update => {
        if (update.docChanged) {
          const nextMd = update.state.doc.toString()
          const nextBlocks = update.state.field(blockTrackerField).blocks
          blocksRef.current = nextBlocks
          lastEmittedMarkdownRef.current = nextMd
          setDocStats({
            lines: update.state.doc.lines,
            chars: update.state.doc.length,
          })

          const slots = getDeepTutorPortalSlots(update.state)
          setPortalSlots(slots)
          callbacksRef.current.onPortalSlotsChange?.(slots)

          if (!suppressEmitRef.current && !update.view.composing) {
            callbacksRef.current.onChange?.(nextMd, nextBlocks)
            callbacksRef.current.onBlocksChange?.(nextBlocks)
          }
          detectTriggers(update.view)
        }

        if (update.selectionSet || update.docChanged || update.transactions.some(tr => tr.effects.some(e => e.is(setMouseSelectingEffect)))) {
          const isMouseSelecting = update.state.field(mouseSelectingField, false)
          const mouseSelectingJustStarted = update.transactions.some(tr =>
            tr.effects.some(effect => effect.is(setMouseSelectingEffect) && effect.value)
          )
          const mouseSelectingJustEnded = update.transactions.some(tr =>
            tr.effects.some(effect => effect.is(setMouseSelectingEffect) && !effect.value)
          )

          if (mouseSelectingJustStarted) {
            callbacksRef.current.onSelectionChange?.(null)
            setContextMenu(null)
          }

          if (!isMouseSelecting && (update.selectionSet || update.docChanged || mouseSelectingJustEnded)) {
            const head = update.state.selection.main.head
            const activeId = getBlockIdAtPos(update.state, head)
            callbacksRef.current.onActiveBlockChange?.(activeId)

            if (
              typewriterRef.current &&
              update.state.selection.main.empty &&
              update.view.hasFocus
            ) {
              update.view.dispatch({
                effects: EditorView.scrollIntoView(head, { y: 'center' }),
              })
            }

            if (!isSourceModeRef.current) {
              callbacksRef.current.onSelectionChange?.(
                getSelectionInfoFromView(update.view)
              )
            }
          }
        }

        if (update.focusChanged) {
          if (update.view.hasFocus) callbacksRef.current.onFocus?.()
          else callbacksRef.current.onBlur?.()
        }
      })

      const domHandlers = EditorView.domEventHandlers({
        keydown(event, view) {
          if (event.isComposing || event.keyCode === 229 || view.composing) {
            return false
          }
          const hasMod = event.ctrlKey || event.metaKey
          const keyLower = event.key.toLowerCase()

          if (hasMod && !event.altKey && keyLower === 'f' && enableSearch) {
            event.preventDefault()
            event.stopPropagation()
            openSearch(false)
            return true
          }
          if (hasMod && !event.altKey && keyLower === 'h' && enableSearch && !readOnly) {
            event.preventDefault()
            event.stopPropagation()
            openSearch(true)
            return true
          }
          if (hasMod && !event.altKey && event.key === '/' && enableSourceMode) {
            event.preventDefault()
            event.stopPropagation()
            toggleSourceMode()
            return true
          }
          if (
            hasMod &&
            !event.altKey &&
            !event.shiftKey &&
            keyLower === 't' &&
            !readOnly &&
            modeRef.current !== 'compact'
          ) {
            event.preventDefault()
            event.stopPropagation()
            transformActiveBlock(view, 'table')
            return true
          }
          if (modeRef.current === 'compact') {
            if (hasMod && event.key === 'Enter') {
              event.preventDefault()
              event.stopPropagation()
              callbacksRef.current.onSubmit?.()
              return true
            }
            if (event.key === 'Escape') {
              event.preventDefault()
              event.stopPropagation()
              callbacksRef.current.onCancel?.()
              return true
            }
          }
          return false
        },
        click(event, view) {
          if (!(event.ctrlKey || event.metaKey)) return false
          if (!view.state.selection.main.empty) return false
          const target = event.target as HTMLElement | null
          const linkEl = target?.closest<HTMLElement>('.cm-dt-link[data-href]')
          const href = linkEl?.getAttribute('data-href')
          if (!href) return false
          event.preventDefault()
          event.stopPropagation()
          openLinkHref(href)
          return true
        },
        contextmenu(event, view) {
          if (!enableContextMenuRef.current) return false
          event.preventDefault()
          event.stopPropagation()

          callbacksRef.current.onCloseSlash?.()
          callbacksRef.current.onClosePageLink?.()
          callbacksRef.current.onCloseMention?.()

          let clickPos: number | null = null
          try {
            const contentRect = view.contentDOM.getBoundingClientRect()
            if (contentRect.width > 0 || contentRect.height > 0) {
              clickPos = view.posAtCoords({ x: event.clientX, y: event.clientY })
            }
          } catch {
            clickPos = null
          }

          let currentState = view.state
          const mainSel = currentState.selection.main
          if (
            clickPos !== null &&
            (mainSel.empty || clickPos < mainSel.from || clickPos > mainSel.to)
          ) {
            view.dispatch({ selection: EditorSelection.cursor(clickPos) })
            view.focus()
            currentState = view.state
          }

          const finalSel = currentState.selection.main
          const hasSelection = !finalSel.empty
          const selectedText = hasSelection
            ? currentState.doc.sliceString(finalSel.from, finalSel.to)
            : ''
          const headingInfo = getHeadingSectionRange(currentState, finalSel.head)
          const sectionText = headingInfo
            ? currentState.doc.sliceString(headingInfo.sectionFrom, headingInfo.sectionTo)
            : null
          let isHeadingFolded = false
          if (headingInfo && headingInfo.sectionTo > headingInfo.lineTo) {
            const folded = foldedRanges(currentState)
            folded.between(headingInfo.lineTo, headingInfo.sectionTo, (from, to) => {
              if (from <= headingInfo.lineTo && to >= headingInfo.sectionTo) {
                isHeadingFolded = true
                return false
              }
            })
          }

          setContextMenu({
            x: event.clientX,
            y: event.clientY,
            readOnly: currentState.readOnly,
            hasSelection,
            selectedText,
            activeFormats: getActiveInlineFormats(currentState, finalSel.from, finalSel.to),
            activeBlockKind: getActiveBlockKind(currentState, finalSel.head),
            linkInfo: getLinkAtPos(currentState, finalSel.head),
            headingInfo,
            isHeadingFolded,
            sectionText,
            blockId: getBlockIdAtPos(currentState, finalSel.head),
            cursorRect: getCaretRect(view, finalSel.head),
          })
          return true
        },
        paste(event, view) {
          if (view.state.readOnly) return false
          const clipboardFiles = Array.from(event.clipboardData?.files || [])
          const itemFiles = clipboardFiles.length
            ? clipboardFiles
            : Array.from(event.clipboardData?.items || [])
                .filter(item => item.kind === 'file')
                .map(item => item.getAsFile())
                .filter((file): file is File => Boolean(file))
          if (!itemFiles.length) return false
          event.preventDefault()
          event.stopPropagation()
          callbacksRef.current.onUploadFiles?.(
            itemFiles,
            getBlockIdAtPos(view.state, view.state.selection.main.head)
          )
          return true
        },
        drop(event, view) {
          if (view.state.readOnly) return false
          const files = Array.from(event.dataTransfer?.files || [])
          if (!files.length) return false
          event.preventDefault()
          event.stopPropagation()
          callbacksRef.current.onUploadFiles?.(
            files,
            getBlockIdAtPos(view.state, view.state.selection.main.head)
          )
          return true
        },
      })

      const startState = EditorState.create({
        doc: startMd,
        extensions: [
          EditorView.lineWrapping,
          drawSelection(),
          dropCursor(),
          history(),
          closeBrackets(),
          bracketAndWrapExtension,
          markdown({ base: markdownLanguage, codeLanguages: CODE_LANGUAGES }),
          editorThemeExtension,
          mouseSelectingField,
          mouseSelectionTracker,
          blockTrackerField,
          deepTutorBlocksField,
          searchExtension(),
          ...(modeRef.current !== 'compact'
            ? [
                markdownFoldService,
                codeFolding({ placeholderText: '···' }),
                foldGutter({
                  markerDOM(open) {
                    const marker = document.createElement('span')
                    marker.className = `cm-dt-fold-chevron${open ? '' : ' is-folded'}`
                    marker.setAttribute('aria-hidden', 'true')
                    marker.textContent = open ? '▾' : '▸'
                    return marker
                  },
                }),
              ]
            : []),
          createMarkdownKeymap(),
          keymap.of([
            ...closeBracketsKeymap,
            ...foldKeymap,
            ...defaultKeymap,
            ...historyKeymap,
            indentWithTab,
          ]),
          livePreviewCompartmentRef.current.of(
            isSourceModeRef.current
              ? [lineNumbers()]
              : [livePreviewBlockField, livePreviewInlinePlugin]
          ),
          readOnlyCompartmentRef.current.of([
            EditorState.readOnly.of(readOnly),
            EditorView.editable.of(!readOnly),
          ]),
          placeholderCompartmentRef.current.of(
            placeholder ? cmPlaceholder(placeholder) : []
          ),
          updateListener,
          domHandlers,
          EditorView.contentAttributes.of({
            role: 'textbox',
            'aria-multiline': 'true',
            ...(testId ? { 'data-testid': testId } : {}),
            ...(ariaLabel ? { 'aria-label': ariaLabel } : {}),
          }),
        ],
      })

      const view = new EditorView({
        state: startState,
        parent: host,
      })

      view.dispatch({
        effects: [
          seedBlocksEffect.of(blocksRef.current),
          setDeepTutorLiveModeEffect.of(!isSourceModeRef.current),
        ],
      })

      viewRef.current = view
      const initialSlots = getDeepTutorPortalSlots(view.state)
      setPortalSlots(initialSlots)
      callbacksRef.current.onPortalSlotsChange?.(initialSlots)

      if (autoFocus && !readOnly) {
        requestAnimationFrame(() => {
          viewRef.current?.focus()
        })
      }

      return () => {
        view.destroy()
        viewRef.current = null
        setPortalSlots([])
        host.innerHTML = ''
      }
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    // Sync readOnly dynamically
    useEffect(() => {
      const view = viewRef.current
      if (!view) return
      view.dispatch({
        effects: readOnlyCompartmentRef.current.reconfigure([
          EditorState.readOnly.of(readOnly),
          EditorView.editable.of(!readOnly),
        ]),
      })
    }, [readOnly])

    // Sync placeholder dynamically
    useEffect(() => {
      const view = viewRef.current
      if (!view) return
      view.dispatch({
        effects: placeholderCompartmentRef.current.reconfigure(
          placeholder ? cmPlaceholder(placeholder) : []
        ),
      })
    }, [placeholder])

    // Sync controlled sourceMode prop
    useEffect(() => {
      if (controlledSourceMode === undefined) return
      if (!viewRef.current) return
      applySourceModeToView(viewRef.current, controlledSourceMode)
    }, [applySourceModeToView, controlledSourceMode])

    // Sync external value / markdown / blocks
    useEffect(() => {
      const view = viewRef.current
      if (!view || view.composing) return
      const externalMd =
        typeof value === 'string'
          ? value
          : typeof markdownProp === 'string'
            ? markdownProp
            : blocks
              ? noteBlocksToMarkdown(blocks)
              : null
      if (externalMd === null) return

      const currentDoc = view.state.doc.toString()
      if (externalMd === currentDoc || externalMd === lastEmittedMarkdownRef.current) {
        if (blocks && !areBlockSignaturesEqual(blocksRef.current, blocks)) {
          blocksRef.current = blocks
          view.dispatch({ effects: seedBlocksEffect.of(blocks) })
        }
        return
      }

      lastEmittedMarkdownRef.current = externalMd
      const nextBlocks = blocks ?? markdownToNoteBlocks(externalMd, blocksRef.current)
      blocksRef.current = nextBlocks

      suppressEmitRef.current = true
      view.dispatch({
        changes: { from: 0, to: view.state.doc.length, insert: externalMd },
        effects: seedBlocksEffect.of(nextBlocks),
      })
      suppressEmitRef.current = false
      setDocStats({
        lines: view.state.doc.lines,
        chars: view.state.doc.length,
      })
      const slots = getDeepTutorPortalSlots(view.state)
      setPortalSlots(slots)
      callbacksRef.current.onPortalSlotsChange?.(slots)
    }, [value, markdownProp, blocks])

    const shellStyle = useMemo(() => {
      const next: CSSProperties & Record<string, string | number | undefined> = {
        ...style,
      }
      if (minHeight !== undefined) {
        next['--dt-editor-min-height'] =
          typeof minHeight === 'number' ? `${minHeight}px` : minHeight
      }
      if (maxHeight !== undefined) {
        next['--dt-editor-max-height'] =
          typeof maxHeight === 'number' ? `${maxHeight}px` : maxHeight
      }
      return Object.keys(next).length ? next : undefined
    }, [style, minHeight, maxHeight])

    return (
      <div
        className={`dt-editor-shell ${className}`.trim()}
        style={shellStyle}
        data-mode={mode}
        data-embedded={embedded ? 'true' : undefined}
        data-focus-mode={focusMode ? 'true' : undefined}
        data-typewriter-mode={typewriterMode ? 'true' : undefined}
        data-source-mode={isSourceMode ? 'true' : undefined}
        data-read-only={readOnly ? 'true' : undefined}
        onScroll={onScroll}
      >
        {enableSearch && (
          <SearchBar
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
            onReplacementChange={nextReplace => {
              setReplaceValue(nextReplace)
              runSearch(
                searchQuery,
                {
                  caseSensitive: isCaseSensitive,
                  wholeWord: isWholeWord,
                  regexp: isRegexp,
                },
                nextReplace
              )
            }}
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
              if (viewRef.current) syncStatsFromResult(runFindNext(viewRef.current))
            }}
            onFindPrevious={() => {
              if (viewRef.current) syncStatsFromResult(runFindPrevious(viewRef.current))
            }}
            onReplaceOne={() => {
              if (!readOnly && viewRef.current) {
                syncStatsFromResult(runReplaceNext(viewRef.current))
              }
            }}
            onReplaceAll={() => {
              if (!readOnly && viewRef.current) {
                syncStatsFromResult(runReplaceAll(viewRef.current))
              }
            }}
            onClose={closeSearch}
          />
        )}

        {isSourceMode && (
          <SourceModeHeader
            lineCount={docStats.lines}
            charCount={docStats.chars}
            onExitSourceMode={() => setSourceMode(false)}
          />
        )}

        <div
          ref={hostRef}
          className={`dt-editor-host ${editorClassName}`.trim()}
          onMouseDown={event => {
            if (readOnly || !viewRef.current || event.button !== 0 || event.shiftKey) return
            if (event.target !== event.currentTarget) return
            const contentEl = hostRef.current?.querySelector('.cm-content')
            const contentBottom = contentEl?.getBoundingClientRect().bottom ?? 0
            if (event.clientY >= contentBottom) {
              const end = viewRef.current.state.doc.length
              viewRef.current.dispatch({ selection: EditorSelection.cursor(end) })
              viewRef.current.focus()
            }
          }}
        />

        {enableContextMenu && (
          <EditorContextMenu
            snapshot={contextMenu}
            extras={contextMenuExtras}
            enableSearch={enableSearch}
            onClose={() => setContextMenu(null)}
            onFormat={type => {
              if (viewRef.current) toggleInlineFormat(viewRef.current, type)
            }}
            onApplyLink={href => {
              if (viewRef.current) applyLink(viewRef.current, href)
            }}
            onOpenLink={openLinkHref}
            onCopyLink={href => {
              void navigator.clipboard?.writeText(href).catch(() => {})
            }}
            onInsertInternalLink={ctx => {
              if (contextMenuExtras?.onInsertPageLink) {
                contextMenuExtras.onInsertPageLink(ctx)
                return
              }
              const view = viewRef.current
              if (!view || view.state.readOnly) return
              const sel = view.state.selection.main
              const selected =
                sel.from < sel.to ? view.state.doc.sliceString(sel.from, sel.to) : ''
              const snippet = selected ? `[[${selected}]]` : '[[]]'
              const caret = selected
                ? sel.from + snippet.length
                : sel.from + 2
              view.dispatch({
                changes: { from: sel.from, to: sel.to, insert: snippet },
                selection: EditorSelection.cursor(caret),
              })
              view.focus()
            }}
            onFindText={query => {
              setSearchOpen(true)
              setSearchShowReplace(false)
              setSearchQuery(query)
              setSearchFocusSignal(n => n + 1)
              runSearch(query, {
                caseSensitive: isCaseSensitive,
                wholeWord: isWholeWord,
                regexp: isRegexp,
              })
            }}
            onTransformBlock={action => {
              if (viewRef.current) transformActiveBlock(viewRef.current, action)
            }}
            onInsertDate={() => {
              if (viewRef.current) {
                insertInlineTextInView(
                  viewRef.current,
                  `${new Date().toLocaleDateString('en-CA')} `
                )
              }
            }}
            onClipboardCut={() => {
              const view = viewRef.current
              if (!view || view.state.readOnly) return
              const sel = view.state.selection.main
              if (sel.empty) return
              const text = view.state.doc.sliceString(sel.from, sel.to)
              void navigator.clipboard?.writeText(text).catch(() => {})
              view.dispatch({
                changes: { from: sel.from, to: sel.to, insert: '' },
                selection: EditorSelection.cursor(sel.from),
              })
              view.focus()
            }}
            onClipboardCopy={() => {
              const view = viewRef.current
              if (!view) return
              const sel = view.state.selection.main
              const text = sel.empty
                ? view.state.doc.lineAt(sel.head).text
                : view.state.doc.sliceString(sel.from, sel.to)
              void navigator.clipboard?.writeText(text).catch(() => {})
            }}
            onClipboardPaste={plainText => {
              const view = viewRef.current
              if (!view || view.state.readOnly) return
              void navigator.clipboard
                ?.readText()
                .then(raw => {
                  if (!raw || !viewRef.current) return
                  const v = viewRef.current
                  const sel = v.state.selection.main
                  const normalized = plainText ? raw.replace(/\r\n?/g, '\n') : raw
                  v.dispatch({
                    changes: { from: sel.from, to: sel.to, insert: normalized },
                    selection: EditorSelection.cursor(sel.from + normalized.length),
                  })
                  v.focus()
                })
                .catch(() => {})
            }}
            onSelectAll={() => {
              if (viewRef.current) {
                selectAll(viewRef.current)
                viewRef.current.focus()
              }
            }}
            onRenameHeading={(info: HeadingSectionInfo) => {
              const view = viewRef.current
              if (!view || view.state.readOnly) return
              view.dispatch({
                selection: EditorSelection.range(info.titleFrom, info.titleTo),
                scrollIntoView: true,
              })
              view.focus()
            }}
            onCopySection={(info: HeadingSectionInfo) => {
              const view = viewRef.current
              if (!view) return
              const text = view.state.doc.sliceString(info.sectionFrom, info.sectionTo)
              void navigator.clipboard?.writeText(text).catch(() => {})
            }}
            onSelectSection={(info: HeadingSectionInfo) => {
              const view = viewRef.current
              if (!view) return
              view.dispatch({
                selection: EditorSelection.range(info.sectionFrom, info.sectionTo),
                scrollIntoView: true,
              })
              view.focus()
            }}
            onToggleFoldSection={(info: HeadingSectionInfo) => {
              const view = viewRef.current
              if (!view || info.sectionTo <= info.lineTo) return
              let currentlyFolded = false
              foldedRanges(view.state).between(info.lineTo, info.sectionTo, (from, to) => {
                if (from <= info.lineTo && to >= info.sectionTo) {
                  currentlyFolded = true
                  return false
                }
              })
              view.dispatch({
                effects: (currentlyFolded ? unfoldEffect : foldEffect).of({
                  from: info.lineTo,
                  to: info.sectionTo,
                }),
              })
              view.focus()
            }}
          />
        )}

        {!isSourceMode &&
          renderDeepTutorBlock &&
          portalSlots.map(slot =>
            slot.domNode
              ? createPortal(renderDeepTutorBlock(slot), slot.domNode, slot.portalId)
              : null
          )}
      </div>
    )
  }
)

export default MarkdownEditor
