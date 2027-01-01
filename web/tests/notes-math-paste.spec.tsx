import { act, fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AppShellProvider } from '@/context/AppShellContext'
import RichMarkdownRenderer from '@/components/common/RichMarkdownRenderer'
import { getMarkdownMathPlugins, preloadMarkdownMath } from '@/components/common/markdown-math-loader'
import NoteEditor from '@/features/notes/components/NoteEditor'
import type { NoteBlock, NotePage } from '@/lib/notes-api'
import { CHAT_MATH_CLIPBOARD_TYPE, encodeChatMathSelection, readChatMathClipboard } from '@/lib/chat-math-clipboard'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))

const matrix = String.raw`\begin{pmatrix}1 & 0 \\ 0 & 1\end{pmatrix}`
const markdown = 'Use $Q$. Literal: $literal$\n\n$$' + matrix + '$$'
const payload = JSON.stringify({
  version: 3,
  blocks: [
    { kind: 'paragraph', parts: [
      { kind: 'text', value: 'Use ' },
      { kind: 'inlineMath', value: 'Q' },
      { kind: 'text', value: '. Literal: ' },
      { kind: 'code', value: '$literal$' },
    ] },
    { kind: 'displayMath', value: matrix },
  ],
})

beforeEach(() => {
  vi.stubGlobal('ClipboardEvent', Event)
  Object.defineProperty(Range.prototype, 'getClientRects', {
    configurable: true,
    value: () => [],
  })
  Object.defineProperty(Range.prototype, 'getBoundingClientRect', {
    configurable: true,
    value: () => new DOMRect(),
  })
})

afterEach(() => {
  Reflect.deleteProperty(Range.prototype, 'getClientRects')
  Reflect.deleteProperty(Range.prototype, 'getBoundingClientRect')
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function mountNote(blocks: NoteBlock[] = []) {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}'))
  const page: NotePage = {
    id: 'note',
    title: 'QR notes',
    content: '',
    blocks,
    revision: 1,
    parent_id: null,
    icon: '',
    cover: '',
    pinned: false,
    archived: false,
    created_at: 1,
    updated_at: 1,
  }
  const onChange = vi.fn()
  const { container, unmount } = render(
    <AppShellProvider>
      <NoteEditor
        page={page}
        suggestions={[]}
        reviewBusy={false}
        onContinueResearch={vi.fn()}
        onReview={vi.fn()}
        onDiscuss={vi.fn()}
        onChange={onChange}
        onReady={vi.fn()}
        onAI={vi.fn()}
        threads={[]}
        activeThread={null}
        threadsInteractive={false}
        onOpenThread={vi.fn()}
        onDeleteThread={vi.fn()}
      />
    </AppShellProvider>
  )
  const editor = container.querySelector<HTMLElement>('.bn-editor[contenteditable=true]')!
  const formulas = () =>
    Array.from(editor.querySelectorAll('annotation[encoding="application/x-tex"]'), node => node.textContent)
  await act(async () => editor.focus())
  return { editor, formulas, onChange, unmount }
}

function paste(editor: HTMLElement, data: Record<string, string>, files: File[] = []) {
  fireEvent.paste(editor, {
    clipboardData: {
      types: [...Object.keys(data), ...(files.length ? ['Files'] : [])],
      files,
      items: files.map(file => ({ type: file.type, getAsFile: () => file })),
      getData: (type: string) => data[type] ?? '',
    },
  })
}

const chatClipboard = { 'text/plain': markdown, [CHAT_MATH_CLIPBOARD_TYPE]: payload }

it('renders copied Chat math as editable note blocks and restores them from saved blocks', async () => {
  const note = await mountNote()
  paste(note.editor, chatClipboard)
  await waitFor(() => expect(note.formulas()).toEqual(['Q', matrix]))
  expect(note.editor.querySelector('code')?.textContent).toBe('$literal$')
  const saved = note.onChange.mock.lastCall?.[0] as NoteBlock[]
  expect(saved).toEqual(expect.arrayContaining([
    expect.objectContaining({ type: 'math', props: expect.objectContaining({ formula: matrix }) }),
  ]))
  note.unmount()
  const reopened = await mountNote(saved)
  await waitFor(() => expect(reopened.formulas()).toEqual(['Q', matrix]))
})

it('uses the normal paste behavior for an ordinary plain-text clipboard', async () => {
  const note = await mountNote()
  paste(note.editor, { 'text/plain': markdown })
  expect(note.editor.textContent).toContain('$Q$')
  expect(note.formulas()).toEqual([])
})

it('pastes the Chat table as editable cells with TeX and reopens its saved blocks', async () => {
  const note = await mountNote()
  const text = (value: string) => ({ kind: 'text', value })
  const table = { kind: 'table', rows: [
    [[text('Symbol')], [text('Value')]],
    [[text('Root')], [{ kind: 'inlineMath', value: String.raw`\sqrt{x}` }]],
    [[text('Empty')], []],
  ] }
  paste(note.editor, {
    'text/plain': 'Symbol\tValue\nRoot\t$\\sqrt{x}$\nEmpty\t',
    [CHAT_MATH_CLIPBOARD_TYPE]: JSON.stringify({ version: 3, blocks: [table] }),
  })
  const checkTable = (editor: HTMLElement) => {
    const rows = Array.from(editor.querySelectorAll('tr'))
    expect(rows.map(row => row.cells.length)).toEqual([2, 2, 2])
    expect(Array.from(rows[0].cells, cell => [cell.tagName, cell.textContent])).toEqual([
      ['TH', 'Symbol'], ['TH', 'Value'],
    ])
    expect(rows[1].cells[1].querySelector('annotation')?.textContent).toBe(String.raw`\sqrt{x}`)
    expect(rows[2].cells[1].textContent).toBe('')
  }
  await waitFor(() => checkTable(note.editor))
  const saved = note.onChange.mock.lastCall?.[0] as NoteBlock[]
  expect(saved.map(block => block.type)).toContain('table')
  note.unmount()
  const reopened = await mountNote(saved)
  await waitFor(() => checkTable(reopened.editor))
})

it('copies GFM column alignment and keeps formulas in the saved and reopened Note table', async () => {
  await preloadMarkdownMath()
  const { container } = render(<RichMarkdownRenderer enableMath content={`| Left | Center | Right | Default |
| :--- | :---: | ---: | --- |
| Root | $x^2$ | $y^2$ | |
| Empty | | | End |`} />)
  const range = document.createRange()
  range.selectNodeContents(container.querySelector('.md-renderer')!)
  const encoded = encodeChatMathSelection(range, getMarkdownMathPlugins()?.renderToString)
  expect(encoded?.plain).toBe('Left\tCenter\tRight\tDefault\nRoot\t$x^2$\t$y^2$\t\nEmpty\t\t\tEnd')
  const transfer = {
    files: [], types: ['text/plain', CHAT_MATH_CLIPBOARD_TYPE],
    getData: (type: string) => type === 'text/plain' ? encoded!.plain : encoded!.custom,
  } as unknown as DataTransfer
  expect(readChatMathClipboard(transfer)?.[0]).toMatchObject({
    kind: 'table', alignments: ['left', 'center', 'right', null],
  })
  const header = container.querySelector('th')!
  header.setAttribute('style', 'text-align: left; color: red;')
  expect(encodeChatMathSelection(range, getMarkdownMathPlugins()?.renderToString)).toBeNull()
  header.setAttribute('style', 'text-align: right;')
  expect(encodeChatMathSelection(range, getMarkdownMathPlugins()?.renderToString)).toBeNull()
  const altered = JSON.parse(encoded!.custom)
  altered.blocks[0].alignments[1] = 'justify'
  expect(readChatMathClipboard({ ...transfer, getData: (type: string) =>
    type === 'text/plain' ? encoded!.plain : JSON.stringify(altered) })).toBeNull()
  const note = await mountNote()
  paste(note.editor, { 'text/plain': encoded!.plain, [CHAT_MATH_CLIPBOARD_TYPE]: encoded!.custom })
  const check = (editor: HTMLElement) => {
    const rows = Array.from(editor.querySelectorAll('tr'))
    expect(rows.map(row => row.cells.length)).toEqual([4, 4, 4])
    expect(rows[1].cells[1].querySelector('annotation')?.textContent).toBe('x^2')
    expect(rows[1].cells[2].querySelector('annotation')?.textContent).toBe('y^2')
    for (const row of rows) {
      expect(row.cells[1].outerHTML).toMatch(/text-align(?:ment)?[=:][" ]*center/)
      expect(row.cells[2].outerHTML).toMatch(/text-align(?:ment)?[=:][" ]*right/)
    }
  }
  await waitFor(() => check(note.editor))
  const saved = note.onChange.mock.lastCall?.[0] as NoteBlock[]
  note.unmount()
  const reopened = await mountNote(saved)
  await waitFor(() => check(reopened.editor))
})

it('preserves the selected LaTeX as text when pasting into a code block', async () => {
  const note = await mountNote([{ id: 'code', type: 'codeBlock', props: {}, content: '' }])
  paste(note.editor, chatClipboard)
  expect(note.editor.querySelector('pre')?.textContent).toContain(markdown)
  expect(note.formulas()).toEqual([])
})

it('pastes a second standalone inline formula at the end of the first', async () => {
  const note = await mountNote()
  const plain = '$Q$'
  const clipboard = {
    'text/plain': plain,
    [CHAT_MATH_CLIPBOARD_TYPE]: JSON.stringify({
      version: 3, blocks: [{ kind: 'paragraph', parts: [{ kind: 'inlineMath', value: 'Q' }] }],
    }),
  }
  paste(note.editor, clipboard)
  await waitFor(() => expect(note.formulas()).toEqual(['Q']))
  paste(note.editor, clipboard)
  await waitFor(() => expect(note.formulas()).toEqual(['Q', 'Q']))
})

it('retains significant spaces in a copied inline code literal beside math', async () => {
  const note = await mountNote()
  const code = 'print("a  b")'
  const blocks = [{ kind: 'paragraph', parts: [
    { kind: 'code', value: code },
    { kind: 'text', value: ' and ' },
    { kind: 'inlineMath', value: 'Q' },
  ] }]
  paste(note.editor, {
    'text/plain': code + ' and $Q$',
    [CHAT_MATH_CLIPBOARD_TYPE]: JSON.stringify({ version: 3, blocks }),
  })
  expect(note.editor.querySelector('code')?.textContent).toBe(code)
  expect(note.formulas()).toEqual(['Q'])
})

it.each([
  ['missing plain text', { [CHAT_MATH_CLIPBOARD_TYPE]: payload }],
  ['mismatched plain text', { ...chatClipboard, 'text/plain': 'Another selection' }],
  ['invalid JSON', { ...chatClipboard, [CHAT_MATH_CLIPBOARD_TYPE]: '{' }],
  ['oversize JSON', { ...chatClipboard, [CHAT_MATH_CLIPBOARD_TYPE]: ' '.repeat(64_001) }],
])('uses normal paste for %s', async (_name, data) => {
  const note = await mountNote()
  paste(note.editor, data)
  expect(note.formulas()).toEqual([])
  if ('text/plain' in data) {
    expect(note.editor.textContent).toContain(data['text/plain']?.split('\n')[0])
  } else {
    expect(note.editor.textContent).toBe('')
  }
})

it.each([
  ['HTML', 'text/html', '<p><strong>Rich HTML</strong></p>', 'strong', 'Rich HTML'],
  ['Markdown', 'text/markdown', '**Rich Markdown**', 'strong', 'Rich Markdown'],
  ['VS Code', 'vscode-editor-data', '{"mode":"javascript"}', 'pre', 'Editor $q$ plain text'],
])('keeps %s on the existing rich paste path', async (_name, type, value, selector, expected) => {
  const note = await mountNote()
  const plain = 'Editor $q$ plain text'
  const custom = JSON.stringify({ version: 3, blocks: [{ kind: 'paragraph', parts: [
    { kind: 'text', value: 'Editor ' }, { kind: 'inlineMath', value: 'q' }, { kind: 'text', value: ' plain text' },
  ] }] })
  paste(note.editor, { 'text/plain': plain, [CHAT_MATH_CLIPBOARD_TYPE]: custom, [type]: value })
  expect(note.editor.querySelector(selector)?.textContent).toBe(expected)
  expect(note.formulas()).toEqual([])
})

it('keeps internal Note HTML on the editor paste path', async () => {
  const note = await mountNote()
  paste(note.editor, {
    ...chatClipboard,
    'blocknote/html': '<p><strong>Copied Note block</strong></p>',
  })
  expect(note.editor.querySelector('strong')?.textContent).toBe('Copied Note block')
  expect(note.formulas()).toEqual([])
})

it('keeps a file-only clipboard on the existing upload path', async () => {
  const note = await mountNote()
  vi.mocked(fetch).mockImplementation(async () => new Response('{"url":"/notes/example.png"}'))
  paste(note.editor, { [CHAT_MATH_CLIPBOARD_TYPE]: payload }, [
    new File(['image bytes'], 'example.png', { type: 'image/png' }),
  ])
  await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/assets'), expect.anything()))
  expect(note.formulas()).toEqual([])
})
