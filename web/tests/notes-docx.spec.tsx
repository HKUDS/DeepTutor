import { BlockNoteEditor } from '@blocknote/core'
import { expect, it } from 'vitest'
import { parseNoteMarkdown } from '@/features/notes/model/markdown'
import type { NoteBlock } from '@/lib/notes-api'

it('keeps imported Word math editable across paragraphs and table cells', () => {
  const editor = BlockNoteEditor.create()
  try {
    const parse = (text: string) => editor.tryParseMarkdownToBlocks(text) as NoteBlock[]
    const formula = '\\frac{a\\_b}{2a}\\lt x\\ast y\\vert z\\%\\$\\&\\#\\{x\\}_{i}^{2}'
    const word = '\\(\\relax ' + formula + '\\)'
    const blocks = parseNoteMarkdown('A ' + word + ' B\n\n| X |\n| --- |\n| ' + word + ' |', parse)
    const math = { type: 'inlineMath', props: { formula } }
    expect(blocks[0].content).toContainEqual(math)
    expect(blocks[1].content).toMatchObject({
      rows: [{ cells: [{}] }, { cells: [{ content: [math] }] }],
    })
    expect(parseNoteMarkdown('`' + word + '`', parse)[0].content).toMatchObject([
      { type: 'text', text: word, styles: { code: true } },
    ])
  } finally {
    editor._tiptapEditor.destroy()
  }
})

it.each([
  ['It costs $5 and ', ' or $6', '\\frac{1}{2}'],
  ['It costs `5 and ', ' or `6', '\\frac{1}{2}'],
  ['See ', ' here', 'www.example.org'],
  ['Show \\`', '\\` here', '\\sqrt[3]{8}'],
])('isolates Word math in %s…%s', (before, after, formula) => {
  const editor = BlockNoteEditor.create()
  try {
    const source = before + '\\(\\relax ' + formula + '\\)' + after
    const blocks = parseNoteMarkdown(
      source,
      text => editor.tryParseMarkdownToBlocks(text) as NoteBlock[]
    )
    expect(blocks[0].content).toMatchObject([
      { type: 'text', text: before.replaceAll('\\`', '`') },
      { type: 'inlineMath', props: { formula } },
      { type: 'text', text: after.replaceAll('\\`', '`') },
    ])
  } finally {
    editor._tiptapEditor.destroy()
  }
})
