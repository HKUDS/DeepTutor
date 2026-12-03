import { markdown, markdownLanguage } from '@codemirror/lang-markdown'
import { foldService } from '@codemirror/language'
import { createRef } from 'react'
import { EditorSelection, EditorState } from '@codemirror/state'
import { EditorView } from '@codemirror/view'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  toggleInlineFormat,
  transformActiveBlock,
} from '@/features/editor/cm/brackets-and-commands'
import {
  livePreviewBlockField,
  livePreviewInlinePlugin,
  markdownFoldService,
  mouseSelectingField,
  setMouseSelectingEffect,
} from '@/features/editor/cm/live-preview'
import {
  MarkdownEditor,
  type MarkdownEditorHandle,
} from '@/features/editor/components/MarkdownEditor'
import { SearchBar } from '@/features/editor/components/SearchBar'
import { SourceModeHeader } from '@/features/editor/components/SourceModeHeader'
import {
  DEEPTUTOR_BLOCK_FENCE_LANG,
  isRichNoteBlock,
  markdownToNoteBlocks,
  noteBlocksToMarkdown,
  parseDeepTutorBlockJson,
  serializeDeepTutorBlockFence,
} from '@/features/editor/model/document-bridge'
import { fitSchema, parseLegacyNoteContent } from '@/features/notes/components/NoteEditor'
import { blockLineCenter } from '@/features/notes/components/NoteThreadMarkers'
import NoteTopBar from '@/features/notes/components/NoteTopBar'
import { countNoteText } from '@/features/notes/model/stats'
import type { NoteBlock, NotePage } from '@/lib/notes-api'

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))
vi.mock('@/components/sidebar/PageBar', () => ({
  useShelfFeature: () => null,
}))

const samplePage: NotePage = {
  id: 'note-1',
  title: 'CodeMirror Guide',
  content: '',
  blocks: [],
  parent_id: null,
  icon: '',
  cover: '',
  pinned: false,
  revision: 1,
  created_at: 1,
  updated_at: 1,
}

describe('countNoteText', () => {
  it('returns zero for empty or null blocks without a title', () => {
    expect(countNoteText(null)).toEqual({ words: 0, characters: 0 })
    expect(countNoteText([])).toEqual({ words: 0, characters: 0 })
    expect(countNoteText([{ id: '1', type: 'paragraph', props: {}, content: [] }])).toEqual({
      words: 0,
      characters: 0,
    })
  })

  it('counts English words and CJK characters accurately', () => {
    const blocks: NoteBlock[] = [
      {
        id: 'h1',
        type: 'heading',
        props: { level: 1 },
        content: [{ type: 'text', text: 'Hello World', styles: {} }],
      },
      {
        id: 'p1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: '学习 CM6 笔记', styles: {} }],
      },
    ]
    expect(countNoteText(blocks)).toEqual({ words: 7, characters: 20 })
  })
})

describe('NoteTopBar writing mode toggles', () => {
  it('exposes Find and replace in the More menu without editor mode toggles or top-bar save status', async () => {
    const onToggleReadingMode = vi.fn()
    const onOpenSearch = vi.fn()
    render(
      <NoteTopBar
        page={samplePage}
        pages={[{ ...samplePage, preview: '' }]}
        invalidParents={new Set()}
        busy={false}
        embedded
        treeOpen={false}
        companionOpen={false}
        readingMode={true}
        onToggleTree={vi.fn()}
        onToggleCompanion={vi.fn()}
        onToggleReadingMode={onToggleReadingMode}
        onOpenSearch={onOpenSearch}
        onNavigate={vi.fn()}
        onOpenPage={vi.fn()}
        onCreatePage={vi.fn()}
        onMetadata={vi.fn()}
        onInsertFavorite={vi.fn()}
        onExport={vi.fn()}
      />
    )

    expect(screen.queryByRole('status')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'More page actions' }))
    const findItem = await screen.findByRole('menuitem', { name: 'Find and replace' })
    expect(findItem).toHaveAttribute('aria-keyshortcuts', 'Control+F')

    expect(screen.queryByRole('menuitemcheckbox', { name: 'Source code mode' })).toBeNull()
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Focus mode' })).toBeNull()
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Typewriter mode' })).toBeNull()

    fireEvent.click(findItem)
    expect(onOpenSearch).toHaveBeenCalledOnce()

    const directToggle = screen.getByRole('button', { name: 'Switch to editing view' })
    expect(directToggle).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(directToggle)
    expect(onToggleReadingMode).toHaveBeenCalledOnce()
  })
})

describe('document-bridge lossless conversion & legacy migration', () => {
  it('round-trips standard Markdown blocks with inline formatting, lists, code, math, tables, and images', () => {
    const source = [
      '# 深度学习笔记',
      '',
      '包含 **加粗**、*斜体*、<u>下划线</u>、<mark>高亮</mark>、~~删除~~、`代码`、[内部链接](/co-writer/p2) 与 $E=mc^2$。',
      '',
      '- 项目 A',
      '- [x] 完成任务',
      '- [ ] 待办任务',
      '',
      '1. 第一步',
      '2. 第二步',
      '',
      '> 引用段落',
      '',
      '```python',
      'print("ok")',
      '```',
      '',
      '$$',
      'a^2 + b^2 = c^2',
      '$$',
      '',
      '| Col1 | Col2 |',
      '| --- | --- |',
      '| 1 | 2 |',
      '',
      '![Diagram](https://example.com/diagram.png)',
      '',
      '---',
    ].join('\n')

    const blocks = markdownToNoteBlocks(source)
    expect(blocks.map(b => b.type)).toEqual([
      'heading',
      'paragraph',
      'bulletListItem',
      'checkListItem',
      'checkListItem',
      'numberedListItem',
      'numberedListItem',
      'quote',
      'codeBlock',
      'math',
      'table',
      'image',
      'divider',
    ])

    const serialized = noteBlocksToMarkdown(blocks)
    expect(serialized).toContain('# 深度学习笔记')
    expect(serialized).toContain('**加粗**')
    expect(serialized).toContain('<u>下划线</u>')
    expect(serialized).toContain('<mark>高亮</mark>')
    expect(serialized).toContain('[内部链接](/co-writer/p2)')
    expect(serialized).toContain('```python\nprint("ok")\n```')
    expect(serialized).toContain('$$\na^2 + b^2 = c^2\n$$')
    expect(serialized).toContain('![Diagram](https://example.com/diagram.png)')
  })

  it('round-trips rich blocks via deeptutor-block fences and preserves stable IDs', () => {
    const richBlocks: NoteBlock[] = [
      { id: 'intro-p', type: 'paragraph', props: {}, content: [{ type: 'text', text: 'Intro', styles: {} }] },
      {
        id: 'learn-1',
        type: 'learning',
        props: { kind: 'quiz', prompt: 'Quiz me', data: '{"questions":[]}' },
        children: [],
      },
      {
        id: 'clip-1',
        type: 'clip',
        props: { title: 'Saved Clip', markdown: '# Hi', sourceUrl: '/co-writer/p1' },
        children: [],
      },
    ]

    expect(isRichNoteBlock(richBlocks[0])).toBe(false)
    expect(isRichNoteBlock(richBlocks[1])).toBe(true)

    const md = noteBlocksToMarkdown(richBlocks)
    expect(md).toContain(`\`\`\`${DEEPTUTOR_BLOCK_FENCE_LANG}\n`)
    expect(serializeDeepTutorBlockFence(richBlocks[1])).toContain('"id":"learn-1"')
    expect(parseDeepTutorBlockJson('not-json')).toBeNull()

    const roundTripped = markdownToNoteBlocks(md, richBlocks)
    expect(roundTripped.map(b => b.id)).toEqual(['intro-p', 'learn-1', 'clip-1'])
  })

  it('strips invalid inline content via fitSchema and migrates legacy markdown via parseLegacyNoteContent', () => {
    const fitted = fitSchema([
      {
        id: 'l1',
        type: 'learning',
        props: { kind: 'timeline' },
        content: [{ type: 'text', text: 'stray' }],
        children: [],
      },
    ])
    expect(fitted[0].content).toBeUndefined()

    const legacy = parseLegacyNoteContent('# Legacy\n\n$$\nx+y\n$$\n\n```mermaid\ngraph TD\nA-->B\n```')
    expect(legacy.map(b => b.type)).toEqual(['heading', 'math', 'learning'])
  })
})

describe('CodeMirror 6 MarkdownEditor Live Preview & Portals', () => {
  it('mounts CM6, renders deeptutor-block portals, updates them, and toggles source mode without losing state', () => {
    const ref = createRef<MarkdownEditorHandle>()
    const onChange = vi.fn()
    const onSourceModeChange = vi.fn()
    const md = [
      '# Title',
      '',
      '```deeptutor-block',
      '{"id":"quiz-1","type":"learning","props":{"kind":"quiz","prompt":"Test"}}',
      '```',
    ].join('\n')

    const { container } = render(
      <MarkdownEditor
        ref={ref}
        mode="notebook"
        value={md}
        onChange={onChange}
        onSourceModeChange={onSourceModeChange}
        renderDeepTutorBlock={slot => (
          <div data-testid={`portal-${slot.blockId}`}>{String(slot.payload?.type || '')}</div>
        )}
      />
    )

    expect(container.querySelector('.cm-editor')).toBeTruthy()
    expect(screen.getByTestId('portal-quiz-1')).toHaveTextContent('learning')
    expect(ref.current?.getDeepTutorBlocks()).toHaveLength(1)

    act(() => {
      const ok = ref.current?.updateDeepTutorBlock('quiz-1', {
        id: 'quiz-1',
        type: 'learning',
        props: { kind: 'quiz', prompt: 'Updated' },
      })
      expect(ok).toBe(true)
    })
    expect(ref.current?.getMarkdown()).toContain('"prompt":"Updated"')

    act(() => {
      ref.current?.toggleSourceMode(true)
    })
    expect(onSourceModeChange).toHaveBeenCalledWith(true)
    expect(screen.getByText('Source code mode')).toBeInTheDocument()
    expect(screen.queryByTestId('portal-quiz-1')).toBeNull()

    act(() => {
      ref.current?.toggleSourceMode(false)
    })
    expect(onSourceModeChange).toHaveBeenLastCalledWith(false)
    expect(screen.getByTestId('portal-quiz-1')).toBeInTheDocument()
  })

  it('completes [[ page links cleanly and supports undo/redo', () => {
    const ref = createRef<MarkdownEditorHandle>()
    render(<MarkdownEditor ref={ref} mode="notebook" value="See [[]]" />)

    act(() => {
      ref.current?.replaceRange(6, 6, '')
      ref.current?.completePageLink('Target Page', '/co-writer/p2')
    })

    expect(ref.current?.getMarkdown()).toBe('See [Target Page](/co-writer/p2) ')

    act(() => {
      ref.current?.undo()
    })
    expect(ref.current?.getMarkdown()).toBe('See [[]]')

    act(() => {
      ref.current?.redo()
    })
    expect(ref.current?.getMarkdown()).toBe('See [Target Page](/co-writer/p2) ')
  })

  it('computes blockLineCenter for CM6 lines and rich block portals', () => {
    const host = document.createElement('div')
    const line = document.createElement('div')
    line.className = 'cm-line'
    line.setAttribute('data-note-block-id', 'b1')
    host.appendChild(line)
    expect(typeof blockLineCenter(host, 'b1')).toBe('number')

    const rich = document.createElement('div')
    rich.className = 'cm-dt-rich-block'
    rich.setAttribute('data-note-block-id', 'b2')
    host.appendChild(rich)
    expect(typeof blockLineCenter(host, 'b2')).toBe('number')
  })

  it('freezes Live Preview replace decorations while mouse-selecting and preserves selection on host clicks', () => {
    const host = document.createElement('div')
    const state = EditorState.create({
      doc: 'Paragraph **bold**\n\n---\n\n> [!note] Tip\n> Hello',
      extensions: [mouseSelectingField, livePreviewBlockField, livePreviewInlinePlugin],
    })
    const view = new EditorView({ state, parent: host })

    const beforeBlockDecos = view.state.field(livePreviewBlockField)
    expect(beforeBlockDecos.size).toBeGreaterThan(0)

    view.dispatch({ effects: setMouseSelectingEffect.of(true) })
    // Move selection across callout & bold while dragging: block decos stay frozen
    view.dispatch({ selection: EditorSelection.range(10, 40) })
    expect(view.state.field(livePreviewBlockField)).toBe(beforeBlockDecos)

    view.dispatch({ effects: setMouseSelectingEffect.of(false) })
    expect(view.state.field(livePreviewBlockField)).not.toBe(beforeBlockDecos)
    view.destroy()

    // Rendered MarkdownEditor keeps selection if clicking/releasing on host padding
    const ref = createRef<MarkdownEditorHandle>()
    const onSelectionChange = vi.fn()
    const { container } = render(
      <MarkdownEditor
        ref={ref}
        mode="notebook"
        value="Alpha Beta Gamma"
        onSelectionChange={onSelectionChange}
      />
    )
    act(() => {
      ref.current?.replaceRange(0, 5, 'Alpha')
    })
    const editorHost = container.querySelector('.dt-editor-host') as HTMLElement
    fireEvent.click(editorHost)
    expect(ref.current?.getMarkdown()).toBe('Alpha Beta Gamma')
    expect(onSelectionChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ text: 'Alpha', from: 0, to: 5 })
    )
  })

  it('supports formatting and block transforms without pre-selecting text', () => {
    const host = document.createElement('div')
    const view = new EditorView({
      state: EditorState.create({
        doc: 'hello world\nsecond line\nthird line',
        selection: EditorSelection.cursor(2),
      }),
      parent: host,
    })

    // Format word under caret without selection
    toggleInlineFormat(view, 'strong')
    expect(view.state.doc.toString()).toBe('**hello** world\nsecond line\nthird line')

    // Toggle heading off/on without selection
    transformActiveBlock(view, 'heading-2')
    expect(view.state.doc.line(1).text).toBe('## **hello** world')
    transformActiveBlock(view, 'heading-2')
    expect(view.state.doc.line(1).text).toBe('**hello** world')

    // Multi-line ordered list numbering
    view.dispatch({ selection: EditorSelection.range(0, view.state.doc.length) })
    transformActiveBlock(view, 'order-list')
    expect(view.state.doc.line(1).text).toBe('1. **hello** world')
    expect(view.state.doc.line(2).text).toBe('2. second line')
    expect(view.state.doc.line(3).text).toBe('3. third line')

    // Footnote insertion on collapsed caret
    view.dispatch({ selection: EditorSelection.cursor(5) })
    transformActiveBlock(view, 'footnote')
    expect(view.state.doc.toString()).toContain('[^1]')
    expect(view.state.doc.toString()).toContain('[^1]: ')

    view.destroy()
  })

  it('renders Obsidian callouts and active heading H1..H6 badges in Live Preview', () => {
    const md = ['# Tracking', '', '> [!warning] Warning', '> - Item 1'].join('\n')
    const { container } = render(<MarkdownEditor mode="notebook" value={md} />)

    // Cursor starts at pos 0 (# Tracking) -> active H1 badge + callout rendered below
    const headingLine = container.querySelector('.cm-line.cm-dt-h1.cm-dt-h-active')
    expect(headingLine).toBeTruthy()
    expect(headingLine?.getAttribute('data-heading-badge')).toBe('H1')

    const callout = container.querySelector('.cm-dt-callout.cm-dt-callout--warning')
    expect(callout).toBeTruthy()
    expect(callout?.textContent).toContain('Warning')
    expect(callout?.textContent).toContain('Item 1')
  })

  it('opens Obsidian-style right-click context menu, preserves selection, and applies actions', () => {
    const ref = createRef<MarkdownEditorHandle>()
    const onAskAI = vi.fn()
    const { container } = render(
      <MarkdownEditor
        ref={ref}
        mode="notebook"
        value={'# Tracking\n\nBody text'}
        contextMenuExtras={{ onAskAI }}
      />
    )

    act(() => {
      ref.current?.replaceRange(2, 10, 'Tracking')
    })

    const content = container.querySelector('.cm-content') as HTMLElement
    fireEvent.contextMenu(content, { clientX: 100, clientY: 120 })

    expect(screen.getByRole('menu', { name: 'Editor context menu' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Find/i })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Rename heading' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Format' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Paragraph settings' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Insert' })).toBeInTheDocument()

    // Open Format submenu and apply Bold while selection ("Tracking") stayed intact
    fireEvent.mouseEnter(screen.getByRole('menuitem', { name: 'Format' }))
    fireEvent.click(screen.getByRole('menuitem', { name: /Bold/ }))
    expect(ref.current?.getMarkdown()).toContain('# **Tracking**')

    // Re-open context menu on heading and trigger Fold / Unfold section
    fireEvent.contextMenu(content, { clientX: 100, clientY: 120 })
    fireEvent.click(screen.getByRole('menuitem', { name: 'Fold section' }))
    expect(container.querySelector('.cm-foldPlaceholder')).toBeTruthy()

    fireEvent.contextMenu(content, { clientX: 100, clientY: 120 })
    expect(screen.getByRole('menuitem', { name: 'Unfold section' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitem', { name: 'Unfold section' }))
    expect(container.querySelector('.cm-foldPlaceholder')).toBeNull()

    // Re-open context menu on heading and trigger Ask Dito about section
    fireEvent.contextMenu(content, { clientX: 100, clientY: 120 })
    fireEvent.click(screen.getByRole('menuitem', { name: 'Ask Dito about section' }))
    expect(onAskAI).toHaveBeenCalledWith(
      expect.objectContaining({
        headingTitle: '**Tracking**',
        sectionText: '# **Tracking**\n\nBody text',
      })
    )
  })

  it('dims revealed Markdown syntax tokens, folds heading sections, and does not hijack Spacebar on blank lines', () => {
    const onRequestAsk = vi.fn()
    const md = ['# Tracking', '', 'Paragraph **bold**', '', '```ts', 'const x = 1', '```'].join(
      '\n'
    )
    const { container } = render(
      <MarkdownEditor mode="notebook" value={md} onRequestAsk={onRequestAsk} />
    )

    // Cursor is at pos 0 (# Tracking) -> HeaderMark `#` is dimmed with `.cm-dt-syntax`
    const syntaxTokens = Array.from(container.querySelectorAll('.cm-dt-syntax')).map(
      el => el.textContent
    )
    expect(syntaxTokens).toContain('#')

    // Pressing Spacebar on an empty line never calls onRequestAsk
    const content = container.querySelector('.cm-content') as HTMLElement
    fireEvent.keyDown(content, { key: ' ' })
    expect(onRequestAsk).not.toHaveBeenCalled()

    // Verify markdownFoldService computes ranges for heading sections & code blocks
    const state = EditorState.create({
      doc: md,
      extensions: [markdown({ base: markdownLanguage }), markdownFoldService],
    })
    const services = state.facet(foldService)
    const h1Fold = services.map(fn => fn(state, 0, state.doc.line(1).to)).find(Boolean)
    expect(h1Fold).toEqual({ from: state.doc.line(1).to, to: state.doc.length })

    const codeStartLine = state.doc.line(5)
    const codeFold = services
      .map(fn => fn(state, codeStartLine.from, codeStartLine.to))
      .find(Boolean)
    expect(codeFold).toEqual({ from: codeStartLine.to, to: state.doc.length })
  })
})

describe('SearchBar & SourceModeHeader controls', () => {
  it('renders SearchBar match counter, toggles, regex errors, replace actions, and keyboard shortcuts', () => {
    const onQueryChange = vi.fn()
    const onReplacementChange = vi.fn()
    const onToggleReplace = vi.fn()
    const onToggleCaseSensitive = vi.fn()
    const onToggleWholeWord = vi.fn()
    const onToggleRegexp = vi.fn()
    const onFindNext = vi.fn()
    const onFindPrevious = vi.fn()
    const onReplaceOne = vi.fn()
    const onReplaceAll = vi.fn()
    const onClose = vi.fn()

    render(
      <SearchBar
        open={true}
        showReplace={true}
        query="foo"
        replacement="bar"
        isCaseSensitive={true}
        isWholeWord={false}
        isRegexp={true}
        currentMatchIndex={1}
        totalMatches={5}
        regexError="Invalid regex"
        onQueryChange={onQueryChange}
        onReplacementChange={onReplacementChange}
        onToggleReplace={onToggleReplace}
        onToggleCaseSensitive={onToggleCaseSensitive}
        onToggleWholeWord={onToggleWholeWord}
        onToggleRegexp={onToggleRegexp}
        onFindNext={onFindNext}
        onFindPrevious={onFindPrevious}
        onReplaceOne={onReplaceOne}
        onReplaceAll={onReplaceAll}
        onClose={onClose}
      />
    )

    expect(screen.getByText('2 / 5')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Invalid regex')

    const findInput = screen.getByLabelText('Find')
    fireEvent.change(findInput, { target: { value: 'baz' } })
    expect(onQueryChange).toHaveBeenCalledWith('baz')

    fireEvent.keyDown(findInput, { key: 'Enter' })
    expect(onFindNext).toHaveBeenCalledOnce()

    fireEvent.keyDown(findInput, { key: 'Enter', shiftKey: true })
    expect(onFindPrevious).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'Match case' }))
    fireEvent.click(screen.getByRole('button', { name: 'Whole word' }))
    fireEvent.click(screen.getByRole('button', { name: 'Regular expression' }))
    fireEvent.click(screen.getByRole('button', { name: 'Toggle replace' }))
    expect(onToggleCaseSensitive).toHaveBeenCalledOnce()
    expect(onToggleWholeWord).toHaveBeenCalledOnce()
    expect(onToggleRegexp).toHaveBeenCalledOnce()
    expect(onToggleReplace).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'Replace' }))
    fireEvent.click(screen.getByRole('button', { name: 'Replace all' }))
    expect(onReplaceOne).toHaveBeenCalledOnce()
    expect(onReplaceAll).toHaveBeenCalledOnce()

    fireEvent.keyDown(screen.getByRole('search'), { key: 'Escape' })
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('renders SourceModeHeader stats and exit action', () => {
    const onExitSourceMode = vi.fn()
    render(<SourceModeHeader lineCount={3} charCount={42} onExitSourceMode={onExitSourceMode} />)
    expect(screen.getByText('Source code mode')).toBeInTheDocument()
    expect(screen.getByText('3 · 42')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Exit source code mode' }))
    expect(onExitSourceMode).toHaveBeenCalledOnce()
  })
})
