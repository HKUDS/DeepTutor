import { expect, it } from 'vitest'
import { grade, remainingMarks } from '@/app/(workspace)/learning/language/listening/dictation'

it('ignores punctuation, case and common contracted forms', () => {
  expect(grade("I'm twenty, don't worry!", 'I am 20 dont worry')).toEqual({ score: 100, marks: [] })
  expect(grade('你好世界', '你好，世界！')?.score).toBe(100)
})
it('aligns incorrect, omitted, and extra words with input offsets', () => {
  const result = grade('I have been learning English for three years.', 'I has been learning English three years.')
  expect(result).toEqual({ score: 75, marks: [
    { kind: 'wrong', start: 2, end: 5 }, { kind: 'missing', start: 28, end: 28 },
  ] })
  expect(grade('a b', 'a c b')?.marks).toEqual([{ kind: 'extra', start: 2, end: 3 }])
})
it('retains untouched marks without grading edits', () => {
  const checked = 'wrong and bad'
  const result = grade('right and good', checked)!
  expect(remainingMarks(result.marks, checked, 'ok and bad')).toEqual([{ kind: 'wrong', start: 7, end: 10 }])
})
