import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { closeHistory, history, redo, undo } from '@tiptap/pm/history'
import { Schema, type Node } from '@tiptap/pm/model'
import { EditorState, TextSelection, type Transaction } from '@tiptap/pm/state'
import { CellSelection, TableMap, tableNodes } from '@tiptap/pm/tables'
import { beforeEach, expect, it, vi } from 'vitest'
import NoteEditor, { type NoteEditorHandle } from '@/features/notes/components/NoteEditor'
import { appendRowFromLastCell } from '@/features/notes/model/table-keys'
import type { NotePage } from '@/lib/notes-api'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, string>) =>
      key.replace(/{{(\w+)}}/g, (_, name) => values?.[name] ?? ''),
    i18n: { language: 'en' },
  }),
}))

const schema = new Schema({
  nodes: {
    doc: { content: '(paragraph | table)+' },
    paragraph: { content: 'text*' },
    text: {},
    ...tableNodes({ tableGroup: 'block', cellContent: 'paragraph', cellAttributes: {} }),
  },
})
type Cell = string | { text: string; colspan?: number; rowspan?: number; header?: boolean }
const table = (rows: Cell[][]) =>
  schema.node(
    'table',
    null,
    rows.map(cells =>
      schema.node(
        'table_row',
        null,
        cells.map(cell => {
          const { text, header, ...span } = typeof cell === 'string' ? { text: cell } : cell
          const attrs = { colspan: 1, rowspan: 1, ...span }
          return schema.node(header ? 'table_header' : 'table_cell', attrs, [
            schema.node('paragraph', null, text ? [schema.text(text)] : []),
          ])
        })
      )
    )
  )
/** Where the text of a cell ends. */
function endOf(doc: Node, text: string) {
  let end = -1
  doc.descendants((node, pos) => {
    if (node.isText && node.text === text) end = pos + node.nodeSize
  })
  return end
}
function caretIn(rows: Cell[][], text: string) {
  const doc = schema.node('doc', null, [table(rows), schema.node('paragraph')])
  const selection = TextSelection.create(doc, endOf(doc, text))
  return EditorState.create({ doc, selection, plugins: [history()] })
}
function press(state: EditorState): EditorState | null {
  let next: EditorState | null = null
  const handled = appendRowFromLastCell(state, (tr: Transaction) => {
    next = state.apply(closeHistory(tr))
  })
  expect(handled).toBe(next !== null)
  return next
}
const TWO_ROWS = [
  ['a', 'b', 'c'],
  ['d', 'e', 'f'],
]

it('appends an empty row from the last cell and moves to its first cell', () => {
  const next = press(caretIn(TWO_ROWS, 'f'))!
  const grown = next.doc.firstChild!
  expect(grown.childCount).toBe(3)
  expect(grown.child(2).childCount).toBe(3)
  expect(grown.child(2).textContent).toBe('')
  expect(grown.child(1).textContent).toBe('def')
  const { $head, empty } = next.selection
  expect(empty).toBe(true)
  expect($head.index(1)).toBe(2)
  expect($head.index(2)).toBe(0)
})

it('leaves every other cell and a selection of cells to the usual keys', () => {
  for (const text of ['a', 'c', 'e']) expect(press(caretIn(TWO_ROWS, text))).toBeNull()
  const state = caretIn(TWO_ROWS, 'f')
  const cells: number[] = []
  state.doc.descendants((node, pos) => {
    if (node.type.spec.tableRole === 'cell') cells.push(pos)
  })
  const selected = state.apply(
    state.tr.setSelection(CellSelection.create(state.doc, cells[4], cells[5]))
  )
  expect(press(selected)).toBeNull()
  const outside = state.apply(
    state.tr.setSelection(TextSelection.create(state.doc, state.doc.content.size - 1))
  )
  expect(press(outside)).toBeNull()
})

it('keeps the grid square around merged cells and out of the header', () => {
  const cases: [Cell[][], string, number][] = [
    [[['a', 'b', 'c'], [{ text: 'wide', colspan: 3 }]], 'wide', 3],
    [[['a', { text: 'tall', rowspan: 2 }], ['last']], 'last', 2],
    [[[{ text: 'only', header: true }, { text: 'head', header: true }]], 'head', 2],
  ]
  for (const [rows, text, width] of cases) {
    const grown = press(caretIn(rows, text))!.doc.firstChild!
    const map = TableMap.get(grown)
    expect(grown.childCount).toBe(rows.length + 1)
    expect(map.problems).toBeNull()
    expect([map.width, map.height]).toEqual([width, rows.length + 1])
    const added = grown.lastChild!
    expect(added.childCount).toBe(width)
    added.forEach(cell => expect(cell.type.spec.tableRole).toBe('cell'))
  }
})

it('is one undo step, apart from the typing before it', () => {
  const state = caretIn(TWO_ROWS, 'f')
  const typed = state.apply(state.tr.insertText('!'))
  let current = press(typed)!
  const apply = (tr: Transaction) => {
    current = current.apply(tr)
  }
  undo(current, apply)
  expect(current.doc.eq(typed.doc)).toBe(true)
  redo(current, apply)
  expect(current.doc.firstChild!.childCount).toBe(3)
  undo(current, apply)
  undo(current, apply)
  expect(current.doc.eq(state.doc)).toBe(true)
})

// The rest drives the real editor, to cover the order its key handlers run in.
beforeEach(() => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response('{}'))
  // jsdom has no layout; the editor measures the caret to scroll to it.
  Object.assign(Range.prototype, {
    getClientRects: () => [],
    getBoundingClientRect: () => new DOMRect(),
  })
  if (!globalThis.CSS?.escape)
    Object.assign(globalThis, { CSS: { ...globalThis.CSS, escape: (value: string) => value } })
})
async function openNote() {
  const page = {
    id: 'note',
    title: 'Table',
    content: '',
    blocks: [
      {
        id: 'grid',
        type: 'table',
        content: { type: 'tableContent', rows: [{ cells: ['a', 'b'] }, { cells: ['c', 'd'] }] },
      },
      { id: 'after', type: 'paragraph', content: 'after' },
    ],
    revision: 1,
    parent_id: null,
    icon: '',
    cover: '',
    pinned: false,
    created_at: 1,
    updated_at: 1,
  } as unknown as NotePage
  let handle!: NoteEditorHandle
  const onChange = vi.fn()
  await act(async () => {
    render(
      <NoteEditor
        page={page}
        suggestions={[]}
        reviewBusy={false}
        onContinueResearch={vi.fn()}
        onReview={vi.fn()}
        onDiscuss={vi.fn()}
        onChange={onChange}
        onReady={ready => {
          handle = ready
        }}
        onAI={vi.fn()}
        threads={[]}
        activeThread={null}
        threadsInteractive={false}
        onOpenThread={vi.fn()}
        onDeleteThread={vi.fn()}
      />
    )
  })
  const text = document.querySelector<HTMLElement>('.bn-editor')!
  Element.prototype.scrollIntoView ??= () => {}
  act(() => handle.focusBlock('grid'))
  const key = (init: KeyboardEventInit & { keyCode?: number }) =>
    act(() => {
      fireEvent.keyDown(document.activeElement ?? text, init)
    })
  const rows = () =>
    (handle.blocks()[0].content as unknown as { rows: unknown[] }).rows.length
  return { handle, text, key, rows, onChange }
}

it('adds a row with Tab in the editor, only when it may be edited and nothing is composing', async () => {
  const { handle, key, rows } = await openNote()
  for (let i = 0; i < 3; i++) key({ key: 'Tab' })
  expect(rows()).toBe(2)
  key({ key: 'Tab', isComposing: true })
  key({ key: 'Tab', keyCode: 229 })
  expect(rows()).toBe(2)
  act(() => handle.setEditable(false))
  key({ key: 'Tab' })
  expect(rows()).toBe(2)
  act(() => handle.setEditable(true))
  key({ key: 'Tab', shiftKey: true })
  expect(rows()).toBe(2)
  key({ key: 'Tab' })
  key({ key: 'Tab' })
  expect(rows()).toBe(3)
  key({ key: 'z', ctrlKey: true })
  expect(rows()).toBe(2)
})

it('opens the table menu with Alt+F10, moves by arrow and returns to the text', async () => {
  const { text, key, rows } = await openNote()
  // Without a layout the menu's position is unknown and it is drawn hidden,
  // which also hides its names from role queries.
  const item = (name: string) => screen.getByText(name).closest('[role="menuitem"]')!
  key({ key: 'F10', altKey: true })
  const menu = await screen.findByRole('menu', { hidden: true })
  const trigger = screen.getByLabelText('Drag or open block menu', { selector: 'button' })
  expect(trigger).toHaveAttribute('aria-haspopup', 'menu')
  expect(trigger).toHaveAttribute('aria-expanded', 'true')
  await waitFor(() => expect(item('Move up')).toHaveFocus())
  key({ key: 'End' })
  expect(item('Toggle header row')).toHaveFocus()
  key({ key: 'ArrowDown' })
  expect(item('Move up')).toHaveFocus()
  key({ key: 'Escape' })
  await waitFor(() => expect(menu).not.toBeInTheDocument())
  expect(text).toHaveFocus()

  key({ key: 'F10', altKey: true })
  const add = await screen.findByText('Add row')
  // A key press on a button arrives as a click without a pointer (detail 0).
  act(() => {
    fireEvent.click(add, { detail: 0 })
  })
  expect(rows()).toBe(3)
  expect(text).toHaveFocus()
})

const marked = () => document.querySelectorAll('.dt-note-table-active')
const hint = () =>
  document
    .querySelector<HTMLElement>('.dt-note-editor')!
    .style.getPropertyValue('--dt-note-table-hint')

it('marks only the table the caret is in, without editing the note or taking focus', async () => {
  const { handle, text, key, rows, onChange } = await openNote()
  expect(marked()).toHaveLength(1)
  expect(marked()[0]).toHaveAttribute('data-content-type', 'table')
  expect(text).toHaveFocus()
  // Composing in a cell leaves the mark, and the text around it, alone.
  const table = marked()[0]
  key({ key: 'Process', keyCode: 229, isComposing: true })
  expect(marked()[0]).toBe(table)
  // The style sheet hides the hint when the page cannot be edited.
  act(() => handle.setEditable(false))
  expect(text).toHaveAttribute('contenteditable', 'false')
  act(() => handle.setEditable(true))
  expect(text).toHaveAttribute('contenteditable', 'true')
  onChange.mockClear()
  act(() => handle.focusBlock('after'))
  expect(marked()).toHaveLength(0)
  act(() => handle.focusBlock('grid'))
  expect(marked()).toHaveLength(1)
  expect(rows()).toBe(2)
  expect(onChange).not.toHaveBeenCalled()
  expect(JSON.stringify(handle.blocks())).not.toContain('dt-note-table-active')
})

it.each([
  ['MacIntel', '⌥F10'],
  ['Win32', 'Alt+F10'],
])('names the menu keys of %s', async (platform, keys) => {
  vi.spyOn(navigator, 'platform', 'get').mockReturnValue(platform)
  await openNote()
  expect(hint()).toBe(
    JSON.stringify(`Tab in the last cell adds a row · ${keys} opens table options`)
  )
})
