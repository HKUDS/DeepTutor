import { expect, it } from 'vitest'
import { writingMarkBackground, writingMarkSpans, type LocatedWritingMark } from '@/app/(shell)/(workspace)/learning/language/writing/writing-marks'

const draft = 'abcdefghij'

function mark(color: LocatedWritingMark['color'], start: number, end: number, addressed = false): LocatedWritingMark {
  return { id: `${color}-${start}-${end}`, color, start, end, addressed, draft_text: draft,
    quote: draft.slice(start, end), range: { start, end } }
}

it('splits overlapping marks into spans carrying every active color', () => {
  const yellow = mark('yellow', 0, 6)
  const purple = mark('purple', 2, 8)
  const green = mark('green', 4, 6)
  expect(writingMarkSpans([yellow, purple, green])).toEqual([
    { start: 0, end: 2, marks: [yellow] },
    { start: 2, end: 4, marks: [yellow, purple] },
    { start: 4, end: 6, marks: [yellow, purple, green] },
    { start: 6, end: 8, marks: [purple] },
  ])
  expect(writingMarkSpans([yellow, green])).toEqual([
    { start: 0, end: 4, marks: [yellow] },
    { start: 4, end: 6, marks: [yellow, green] },
  ])
})

it('composites distinct pigments consistently while keeping addressed marks lighter', () => {
  const yellow = mark('yellow', 0, 6)
  const addressedYellow = mark('yellow', 2, 6, true)
  const purple = mark('purple', 0, 6, true)
  const mixed = writingMarkBackground([purple, addressedYellow, yellow])
  expect(mixed).toBe(`${writingMarkBackground([yellow])}, ${writingMarkBackground([purple])}`)
  expect(mixed).toBe(writingMarkBackground([yellow, purple, addressedYellow]))
  expect(mixed).toContain('#fcd34d var(--mark-opacity)')
  expect(mixed).toContain('#c4b5fd var(--mark-addressed-opacity)')
  expect(writingMarkBackground([addressedYellow])).toContain('#fcd34d var(--mark-addressed-opacity)')
})
