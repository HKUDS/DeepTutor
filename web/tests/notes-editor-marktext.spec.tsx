import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  DeepTutorBlock,
  Muya,
  ParagraphFrontButton,
  collectDeepTutorBlockSlots,
  parseDeepTutorBlockJson as parseMuyaDeepTutorBlockJson,
  type IMuyaPluginEntry,
} from '@marktext/muya'
import { MarkTextSearchBar } from '@/features/marktext/components/MarkTextSearchBar'
import { MarkTextSourceView } from '@/features/marktext/components/MarkTextSourceView'
import {
  DEEPTUTOR_BLOCK_FENCE_LANG,
  isRichNoteBlock,
  markTextMarkdownToNoteBlocks,
  noteBlocksToMarkTextMarkdown,
  parseDeepTutorBlockJson,
  serializeDeepTutorBlockFence,
} from '@/features/marktext/model/document-bridge'
import { fitSchema, parseLegacyNoteContent } from '@/features/notes/components/NoteEditor'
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
  title: 'MarkText Guide',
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

const activeMuyas: Muya[] = []

afterEach(() => {
  while (activeMuyas.length > 0) {
    const instance = activeMuyas.pop()
    const domNode = instance?.domNode
    instance?.destroy()
    if (domNode && domNode !== document.body) {
      domNode.remove()
    }
  }
})

describe('countNoteText', () => {
  it('returns zero for empty or null blocks without a title', () => {
    expect(countNoteText(null)).toEqual({ words: 0, characters: 0 })
    expect(countNoteText([])).toEqual({ words: 0, characters: 0 })
    expect(countNoteText([{ id: '1', type: 'paragraph', props: {}, content: [] }])).toEqual({
      words: 0,
      characters: 0,
    })
  })

  it('counts English words and characters accurately', () => {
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
        content: [{ type: 'text', text: "It's clean and fast.", styles: {} }],
      },
    ]
    expect(countNoteText(blocks)).toEqual({ words: 6, characters: 31 })
  })

  it('counts CJK characters individually and handles mixed CJK + Latin text', () => {
    const blocks: NoteBlock[] = [
      {
        id: 'p1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: '学习 MarkText 笔记', styles: {} }],
      },
    ]
    expect(countNoteText(blocks)).toEqual({ words: 5, characters: 14 })
  })

  it('walks nested children, code blocks, tables, and optional title', () => {
    const blocks: NoteBlock[] = [
      {
        id: 'list',
        type: 'bulletListItem',
        props: {},
        content: [{ type: 'text', text: 'Parent item', styles: {} }],
        children: [
          {
            id: 'child',
            type: 'paragraph',
            props: {},
            content: [{ type: 'text', text: 'Nested note', styles: {} }],
          },
        ],
      },
      {
        id: 'code',
        type: 'codeBlock',
        props: { language: 'ts' },
        content: [{ type: 'text', text: 'const x = 1', styles: {} }],
      },
      {
        id: 'tbl',
        type: 'table',
        props: {},
        content: {
          rows: [{ cells: [[{ type: 'text', text: 'Alpha' }], [{ type: 'text', text: 'Beta' }]] }],
        },
      },
    ]
    const stats = countNoteText(blocks, 'Title')
    expect(stats.words).toBe(10)
    expect(stats.characters).toBe('TitleParent itemNested noteconst x = 1AlphaBeta'.length)
  })
})

describe('NoteTopBar writing mode toggles', () => {
  it('exposes Find and replace, Source code mode, Focus mode, and Typewriter mode in the More menu', async () => {
    const onToggleFocusMode = vi.fn()
    const onToggleTypewriterMode = vi.fn()
    const onToggleSourceMode = vi.fn()
    const onOpenSearch = vi.fn()
    render(
      <NoteTopBar
        page={samplePage}
        pages={[{ ...samplePage, preview: '' }]}
        invalidParents={new Set()}
        status="Saved"
        busy={false}
        embedded
        treeOpen={false}
        companionOpen={false}
        focusMode={true}
        typewriterMode={false}
        sourceMode={true}
        onToggleTree={vi.fn()}
        onToggleCompanion={vi.fn()}
        onToggleFocusMode={onToggleFocusMode}
        onToggleTypewriterMode={onToggleTypewriterMode}
        onToggleSourceMode={onToggleSourceMode}
        onOpenSearch={onOpenSearch}
        onNavigate={vi.fn()}
        onOpenPage={vi.fn()}
        onCreatePage={vi.fn()}
        onMetadata={vi.fn()}
        onInsertFavorite={vi.fn()}
        onExport={vi.fn()}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: 'More page actions' }))
    const findItem = await screen.findByRole('menuitem', { name: 'Find and replace' })
    const sourceItem = screen.getByRole('menuitemcheckbox', { name: 'Source code mode' })
    const focusItem = screen.getByRole('menuitemcheckbox', { name: 'Focus mode' })
    const typewriterItem = screen.getByRole('menuitemcheckbox', { name: 'Typewriter mode' })

    expect(findItem).toHaveAttribute('aria-keyshortcuts', 'Control+F')
    expect(sourceItem).toHaveAttribute('aria-checked', 'true')
    expect(sourceItem).toHaveAttribute('aria-keyshortcuts', 'Control+Slash')
    expect(focusItem).toHaveAttribute('aria-checked', 'true')
    expect(typewriterItem).toHaveAttribute('aria-checked', 'false')

    fireEvent.click(findItem)
    expect(onOpenSearch).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'More page actions' }))
    fireEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Source code mode' }))
    expect(onToggleSourceMode).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'More page actions' }))
    fireEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Focus mode' }))
    expect(onToggleFocusMode).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'More page actions' }))
    fireEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Typewriter mode' }))
    expect(onToggleTypewriterMode).toHaveBeenCalledOnce()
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

    const blocks = markTextMarkdownToNoteBlocks(source)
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
    expect(blocks[0].props).toEqual({ level: 1 })
    expect(blocks[3].props).toEqual({ checked: true })
    expect(blocks[4].props).toEqual({ checked: false })
    expect(blocks[8].props).toEqual({ language: 'python' })
    expect(blocks[9].props).toEqual({ formula: 'a^2 + b^2 = c^2' })
    expect(blocks[11].props).toMatchObject({
      url: 'https://example.com/diagram.png',
      caption: 'Diagram',
    })

    const serialized = noteBlocksToMarkTextMarkdown(blocks)
    expect(serialized).toContain('# 深度学习笔记')
    expect(serialized).toContain('**加粗**')
    expect(serialized).toContain('<u>下划线</u>')
    expect(serialized).toContain('<mark>高亮</mark>')
    expect(serialized).toContain('[内部链接](/co-writer/p2)')
    expect(serialized).toContain('```python\nprint("ok")\n```')
    expect(serialized).toContain('$$\na^2 + b^2 = c^2\n$$')
    expect(serialized).toContain('![Diagram](https://example.com/diagram.png)')
  })

  it('round-trips learning, clip, callout, and taskView blocks via deeptutor-block fences', () => {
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
      {
        id: 'callout-1',
        type: 'callout',
        props: { tone: 'tip', title: 'Key Idea' },
        content: [{ type: 'text', text: 'Remember this', styles: {} }],
        children: [],
      },
      {
        id: 'task-1',
        type: 'taskView',
        props: { filter: 'open' },
        children: [],
      },
      {
        id: 'list-with-rich',
        type: 'bulletListItem',
        props: {},
        content: [{ type: 'text', text: 'Parent', styles: {} }],
        children: [
          { id: 'nested-call', type: 'callout', props: { tone: 'info' }, children: [] },
        ],
      },
    ]

    expect(isRichNoteBlock(richBlocks[0])).toBe(false)
    expect(isRichNoteBlock(richBlocks[1])).toBe(true)
    expect(isRichNoteBlock(richBlocks[5])).toBe(true)

    const markdown = noteBlocksToMarkTextMarkdown(richBlocks)
    expect(markdown).toContain(`\`\`\`${DEEPTUTOR_BLOCK_FENCE_LANG}\n`)
    expect(serializeDeepTutorBlockFence(richBlocks[1])).toContain('"id":"learn-1"')
    expect(parseDeepTutorBlockJson('not-json')).toBeNull()

    const roundTripped = markTextMarkdownToNoteBlocks(markdown)
    expect(roundTripped.map(b => [b.id, b.type])).toEqual([
      [roundTripped[0].id, 'paragraph'],
      ['learn-1', 'learning'],
      ['clip-1', 'clip'],
      ['callout-1', 'callout'],
      ['task-1', 'taskView'],
      ['list-with-rich', 'bulletListItem'],
    ])
    expect(roundTripped[1].props).toEqual(richBlocks[1].props)
    expect(roundTripped[2].props).toEqual(richBlocks[2].props)
    expect(roundTripped[3].content).toEqual(richBlocks[3].content)
    expect(roundTripped[4].props).toEqual(richBlocks[4].props)
    expect(roundTripped[5].children?.[0].id).toBe('nested-call')
  })

  it('preserves stable block IDs across live edits without stealing rich block IDs', () => {
    const initial: NoteBlock[] = [
      {
        id: 'stable-h1',
        type: 'heading',
        props: { level: 1 },
        content: [{ type: 'text', text: 'Title', styles: {} }],
      },
      {
        id: 'stable-p1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'Original body', styles: {} }],
      },
      {
        id: 'rich-learn',
        type: 'learning',
        props: { kind: 'timeline' },
        children: [],
      },
    ]

    const editedMarkdown = [
      '# Title',
      '',
      'Edited body text',
      '',
      serializeDeepTutorBlockFence(initial[2]),
    ].join('\n')

    const updated = markTextMarkdownToNoteBlocks(editedMarkdown, initial)
    expect(updated.map(b => b.id)).toEqual(['stable-h1', 'stable-p1', 'rich-learn'])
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
      {
        id: 'c1',
        type: 'clip',
        props: { title: 'Saved' },
        content: [{ type: 'text', text: 'stray' }],
        children: [],
      },
    ])
    expect(fitted[0].content).toBeUndefined()
    expect(fitted[1].content).toBeUndefined()

    const legacy = parseLegacyNoteContent('# Legacy\n\n$$\nx+y\n$$\n\n```mermaid\ngraph TD\nA-->B\n```')
    expect(legacy.map(b => b.type)).toEqual(['heading', 'math', 'learning'])
  })
})

describe('vendored @marktext/muya source fixes & deeptutor-block', () => {
  function mountMuya(markdown: string, plugins: IMuyaPluginEntry[] = []) {
    const host = document.createElement('div')
    document.body.appendChild(host)
    const muya = new Muya(host, {
      markdown,
      plugins,
    })
    muya.init()
    activeMuyas.push(muya)
    return muya
  }

  it('fixes Chromium trailing-newline code block cursor overshoot in Content.prototype.autoPair', () => {
    const muya = mountMuya('```ts\n# hi\n```')
    const codeContent = muya.editor.scrollPage?.firstContentInDescendant()
    expect(codeContent).toBeTruthy()
    const content = codeContent!
    content._text = '# hi\n'
    muya.editor.selection.anchor = { offset: 5 }
    muya.editor.selection.focus = { offset: 5 }

    // Case 1: Chromium keeps trailing \n and overshoots offset past text.length
    const startOvershoot = { offset: 7 }
    const endOvershoot = { offset: 7 }
    const res1 = content.autoPair(
      new InputEvent('input', { data: '-', inputType: 'insertText' }),
      '# hi\n-',
      startOvershoot,
      endOvershoot
    )
    expect(res1.text).toBe('# hi\n-')
    expect(startOvershoot.offset).toBe(6)
    expect(endOvershoot.offset).toBe(6)

    // Case 2: Chromium inserts before <span class="mu-line-end">\n</span>
    const startBeforeNl = { offset: 5 }
    const endBeforeNl = { offset: 5 }
    const res2 = content.autoPair(
      new InputEvent('input', { data: '-', inputType: 'insertText' }),
      '# hi-\n',
      startBeforeNl,
      endBeforeNl
    )
    expect(res2.text).toBe('# hi\n-')
    expect(startBeforeNl.offset).toBe(6)
    expect(endBeforeNl.offset).toBe(6)
  })

  it('clamps DOM offsets in Selection._select and Selection._setFocus without throwing IndexSizeError', () => {
    const muya = mountMuya('Hello world')
    const selection = muya.editor.selection as unknown as {
      _select: (startNode: Node, startOffset: number, endNode?: Node, endOffset?: number) => Range
      _setFocus: (focusNode: Node, focusOffset: number) => void
    }

    const container = document.createElement('div')
    const textNode = document.createTextNode('abc')
    const span = document.createElement('span')
    container.append(textNode, span)
    document.body.appendChild(container)

    const range = selection._select(textNode, 99, container, 42)
    expect(range.startOffset).toBe(3)
    expect(range.endOffset).toBe(2)

    expect(() => selection._setFocus(textNode, -5)).not.toThrow()
    expect(document.getSelection()?.focusOffset).toBe(0)
  })

  it('parses deeptutor-block fences, collects portal slots, updates blocks, and cleans up on destroy', async () => {
    const md = [
      'Paragraph above',
      '',
      '```deeptutor-block',
      '{"id":"quiz-1","type":"learning","props":{"kind":"quiz","prompt":"Test"}}',
      '```',
    ].join('\n')

    const muya = mountMuya(md, [
      { plugin: ParagraphFrontButton as unknown as IMuyaPluginEntry['plugin'], options: {} },
    ])
    const changeSpy = vi.fn()
    muya.on('deeptutor-blocks-change', changeSpy)

    const slots = collectDeepTutorBlockSlots(muya)
    expect(slots).toHaveLength(1)
    expect(slots[0].blockId).toBe('quiz-1')
    expect(slots[0].payload?.type).toBe('learning')
    expect(slots[0].domNode.tagName.toLowerCase()).toBe('figure')
    expect(slots[0].domNode.getAttribute('contenteditable')).toBe('false')
    expect(slots[0].domNode.dataset.noteBlockId).toBe('quiz-1')
    expect(slots[0].domNode.dataset.dtPortalId).toBe(slots[0].portalId)

    expect(parseMuyaDeepTutorBlockJson('{"id":"b1","type":"clip"}')).toEqual({
      id: 'b1',
      type: 'clip',
    })
    expect(parseMuyaDeepTutorBlockJson('[1,2,3]')).toBeNull()
    expect(DeepTutorBlock.blockName).toBe('deeptutor-block')

    const updated = muya.updateDeepTutorBlock(
      'quiz-1',
      { id: 'quiz-1', type: 'learning', props: { kind: 'quiz', prompt: 'Updated' } },
      'api'
    )
    expect(updated).toBe(true)
    await act(async () => {
      await Promise.resolve()
    })
    expect(changeSpy).toHaveBeenCalled()
    expect(muya.getMarkdown()).toContain('"prompt":"Updated"')
    expect(document.querySelector('.mu-front-button-wrapper')).toBeTruthy()

    muya.destroy()
    expect(document.querySelector('.mu-front-button-wrapper')).toBeNull()
    expect(muya.isDestroyed).toBe(true)
  })
})

describe('MarkTextSearchBar & MarkTextSourceView controls', () => {
  it('renders MarkTextSearchBar match counter, toggles, regex errors, replace actions, and keyboard shortcuts', () => {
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

    const { rerender } = render(
      <MarkTextSearchBar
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

    rerender(
      <MarkTextSearchBar
        open={true}
        showReplace={true}
        query="missing"
        replacement="bar"
        isCaseSensitive={false}
        isWholeWord={false}
        isRegexp={false}
        currentMatchIndex={-1}
        totalMatches={0}
        readOnly={true}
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
    expect(screen.getByText('No matches')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Toggle replace' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Replace all' })).toBeNull()
  })

  it('renders MarkTextSourceView line numbers, handles IME safely, indents with Tab, and exits on Ctrl+/', () => {
    const onChange = vi.fn()
    const onExitSourceMode = vi.fn()

    render(
      <MarkTextSourceView
        value={'# Title\nBody'}
        autoFocus={false}
        onChange={onChange}
        onExitSourceMode={onExitSourceMode}
      />
    )

    expect(screen.getByText('Source code mode')).toBeInTheDocument()
    expect(screen.getByText('2 · 12')).toBeInTheDocument()

    const textarea = screen.getByLabelText('Source code mode') as HTMLTextAreaElement

    // IME composition must not emit onChange until compositionEnd
    fireEvent.compositionStart(textarea, { target: { value: '# Title\nBody' } })
    fireEvent.change(textarea, { target: { value: '# Title\nBodyzhong' } })
    expect(onChange).not.toHaveBeenCalled()
    fireEvent.compositionEnd(textarea, { target: { value: '# Title\nBody中' } })
    expect(onChange).toHaveBeenCalledWith('# Title\nBody中')

    // Tab indentation
    textarea.setSelectionRange(0, 0)
    fireEvent.keyDown(textarea, { key: 'Tab' })
    expect(onChange).toHaveBeenLastCalledWith('  # Title\nBody')

    // Ctrl+/ exits source mode
    fireEvent.keyDown(textarea, { key: '/', ctrlKey: true })
    expect(onExitSourceMode).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'Exit source code mode' }))
    expect(onExitSourceMode).toHaveBeenCalledTimes(2)
  })
})
