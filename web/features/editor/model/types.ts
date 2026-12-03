import type { CSSProperties, ReactNode } from 'react'
import type { NoteBlock } from '@/lib/notes-api'

export type EditorMode = 'notebook' | 'document' | 'compact'

export type EditorFormatType =
  | 'strong'
  | 'em'
  | 'u'
  | 'del'
  | 'mark'
  | 'inline_code'
  | 'inline_math'
  | 'link'
  | 'clear'

export type EditorBlockAction =
  | 'paragraph'
  | 'heading-1'
  | 'heading-2'
  | 'heading-3'
  | 'heading-4'
  | 'heading-5'
  | 'heading-6'
  | 'bullet-list'
  | 'order-list'
  | 'task-list'
  | 'block-quote'
  | 'callout'
  | 'footnote'
  | 'code-block'
  | 'table'
  | 'math-block'
  | 'mermaid'
  | 'thematic-break'

export interface EditorContextMenuContext {
  blockId: string | null
  hasSelection: boolean
  selectedText: string
  headingTitle: string | null
  sectionText: string | null
  cursorRect: DOMRect
}

export interface EditorContextMenuExtras {
  onAskAI?: (ctx: EditorContextMenuContext, instruction?: string) => void
  onInsertPageLink?: (ctx: EditorContextMenuContext) => void
  onInsertSource?: (ctx: EditorContextMenuContext) => void
  onInsertFavorite?: (ctx: EditorContextMenuContext) => void
  onUploadMedia?: (ctx: EditorContextMenuContext) => void
  onInsertRichBlock?: (kind: string, ctx: EditorContextMenuContext) => void
}

export interface EditorSelectionInfo {
  blockId: string | null
  text: string
  from: number
  to: number
  rect: DOMRect
  formats: string[]
  isLink: boolean
  linkHref: string
}

export interface DeepTutorPortalSlot {
  portalId: string
  blockId: string
  payload: Record<string, unknown> | null
  rawText: string
  domNode: HTMLElement
}

export interface MarkdownEditorHandle {
  focus: (position?: 'start' | 'end') => void
  getMarkdown: () => string
  setMarkdown: (markdown: string, autoFocus?: boolean) => void
  getBlocks: () => NoteBlock[]
  format: (type: EditorFormatType) => void
  setLink: (href: string) => void
  transformBlock: (action: EditorBlockAction) => void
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
  replaceRange: (from: number, to: number, replacement: string) => boolean
  hasActiveSelection: () => boolean
  focusBlock: (blockId: string) => boolean
  getLineYs: () => Map<number, number>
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
}

export interface MarkdownEditorProps {
  mode?: EditorMode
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
  enableContextMenu?: boolean
  contextMenuExtras?: EditorContextMenuExtras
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
  onSelectionChange?: (info: EditorSelectionInfo | null) => void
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
