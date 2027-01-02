import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { Transaction } from '@tiptap/pm/state'
import { Schema } from '@tiptap/pm/model'
import { EditorState, TextSelection } from '@tiptap/pm/state'
import { expect, it, vi } from 'vitest'
import NotePageHead from '@/features/notes/components/NotePageHead'
import { opensInsertMenu } from '@/features/notes/model/insert-trigger'
import type { NotePage } from '@/lib/notes-api'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))

const schema = new Schema({
  nodes: {
    doc: { content: 'block+' },
    paragraph: { group: 'block', content: 'inline*' },
    code: { group: 'block', content: 'text*', code: true },
    cell: { group: 'block tableContent', content: 'inline*' },
    text: { group: 'inline' },
    formula: { group: 'inline', inline: true, atom: true },
  },
})
/** A block holding `before|after`, with the caret at the bar. */
function caret(before: string, after = '', type = 'paragraph', lead?: 'formula'): Transaction {
  const text = before + after
  const content = [
    ...(lead ? [schema.node(lead)] : []),
    ...(text ? [schema.text(text)] : []),
  ]
  const doc = schema.node('doc', null, [schema.node(type, null, content)])
  const state = EditorState.create({ doc })
  return state.tr.setSelection(
    TextSelection.create(doc, 1 + (lead ? 1 : 0) + before.length)
  )
}

it('opens at the start of a line only', () => {
  expect(opensInsertMenu(caret(''), '/')).toBe(true)
  expect(opensInsertMenu(caret('  '), '/')).toBe(true)
  expect(opensInsertMenu(caret('', 'text after'), '/')).toBe(true)
  for (const before of ['2', '2/4=1', 'a ', '一半', 'https:'])
    expect(opensInsertMenu(caret(before), '/')).toBe(false)
  expect(opensInsertMenu(caret('', '', 'paragraph', 'formula'), '/')).toBe(false)
})
it('keeps the Chinese trigger to empty blocks, and both out of code and tables', () => {
  expect(opensInsertMenu(caret(''), '、')).toBe(true)
  expect(opensInsertMenu(caret('', '后文'), '、')).toBe(false)
  expect(opensInsertMenu(caret('苹果'), '、')).toBe(false)
  for (const trigger of ['/', '、'])
    for (const type of ['code', 'cell'])
      expect(opensInsertMenu(caret('', '', type), trigger)).toBe(false)
})

it('measures the title again when its column narrows', async () => {
  let resized = () => {}
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resized = callback
      }
      observe() {}
      disconnect() {}
    }
  )
  let width = 600
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width)
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(() =>
    width < 400 ? 92 : 46
  )
  const page = { id: 'p', title: 'A long title', icon: '', cover: '' } as NotePage
  const onTitle = vi.fn()
  render(<NotePageHead page={page} disabled={false} onTitle={onTitle} onMetadata={vi.fn()} />)
  const title = screen.getByRole('textbox', { name: 'Page title' })
  expect(title.style.height).toBe('46px')
  width = 300
  act(() => resized())
  await waitFor(() => expect(title.style.height).toBe('92px'))
  fireEvent.change(title, { target: { value: 'Edited' } })
  expect(onTitle).toHaveBeenCalledWith('Edited')
  vi.unstubAllGlobals()
})
