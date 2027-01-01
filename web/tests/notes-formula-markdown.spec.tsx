import { expect, it, vi } from 'vitest'
import { parseLegacyNoteContent } from '@/features/notes/components/NoteEditor'
import { blockPreview } from '@/features/notes/model/blocks'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))

/** The formulas a page gets from `markdown`, through the editor's own Markdown parser. */
function formulas(markdown: string) {
  const found: string[] = []
  JSON.stringify(parseLegacyNoteContent(markdown), (_, value) => {
    if (value?.type === 'inlineMath') found.push(value.props.formula.trim())
    return value
  })
  return found
}
const preview = (markdown: string) => parseLegacyNoteContent(markdown).map(blockPreview).join('\n')

const X = '\\hat{x}_{1} + \\hat{x}_{2}'
const Y = 'a*b*c'

it.each([
  ['a paragraph', `Here $${X}$ and $${Y}$.`],
  ['Chinese text', `设$${X}$为$${Y}$的值`],
  ['a heading', `## $${X}$ and $${Y}$`],
  ['a list', `- $${X}$\n  1. $${Y}$`],
  ['a quote', `> $${X}$ and $${Y}$`],
  ['a table', `| a | b |\n| --- | --- |\n| $${X}$ | $${Y}$ |`],
  ['emphasis', `**Note $${X}$** and *see $${Y}$ here*`],
  ['dollars with inner spaces', `$ ${X} $ and $ ${Y} $`],
])('keeps the source of formulas in %s', (_, markdown) => {
  expect(formulas(markdown)).toEqual([X, Y])
})

it.each([
  ['one subscript per formula', 'CO$_2$ and H$_2$O', ['_2', '_2']],
  ['stars', '$X_*$, $f^*$ and $W^*$', ['X_*', 'f^*', 'W^*']],
  ['braces', '$\\{x_1, x_2\\}$', ['\\{x_1, x_2\\}']],
  ['LaTeX that was escaped for Markdown', '$\\\\hat{x}\\_1 + y\\_2$', ['\\hat{x}_1 + y_2']],
  ['a Word equation in the same line', `$${Y}$, \\(\\relax {x}_{1}\\)`, [Y, '{x}_{1}']],
  ['an escaped pipe in a table', '| a |\n| --- |\n| $P(A\\|B)$ |', ['P(A|B)']],
])('reads %s', (_, markdown, expected) => {
  expect(formulas(markdown)).toEqual(expected)
})

it('keeps the text of formulas that a page does not render', () => {
  const link = `[$${X}$](https://example.com)`
  expect(preview(link)).toBe(link)
  expect(preview(`So $$${X}$$ holds`)).toBe(`So $$${X}$$ holds`)
})

it.each([
  ['names in bold', '**$foo_a** and **$foo_b**, *$c* or *$d*'],
  ['amounts', 'Between *5$* and *10$*, or (5$) *or* (10$)'],
  ['mixed amounts', '$NVDA trades at *120$*, up from $5'],
  ['a price list', '*5$*, *8$* and *9$*'],
  ['prices around a word', 'It is $5 **or** 6$'],
  ['a variable and its link', '*$data*: see [$data](#data)'],
  ['shell variables', 'Set ${HOME} or *$PATH*'],
  ['a link', '[docs](https://example.com/?$a_b=*c*&$top=5)'],
  ['code', '`$a_1 * b_1 * c$` and `$x` *or* `$y`'],
  ['a code block', '```python\n$a_1 * b_1 * c$\n```'],
])('leaves %s alone', (_, markdown) => {
  expect(formulas(markdown)).toEqual([])
  expect(preview(markdown)).toBe(markdown)
  // The preview writes italics and a literal `*` the same way, so look at the text as well.
  const text = JSON.stringify(parseLegacyNoteContent(markdown), (_, value) =>
    value?.type === 'codeBlock' || value?.type === 'link' || value?.styles?.code ? null : value
  )
  expect(text).not.toContain('*')
})
