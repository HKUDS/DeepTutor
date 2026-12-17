import { expect, it } from 'vitest'
import { extractWords, grade, gradeSlots, remainingMarks, wordSlots } from '@/app/(workspace)/learning/language/listening/dictation'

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

it('extracts word slots with first-character hints and surrounding punctuation', () => {
  expect(wordSlots('"I\'m learning," 你好!')).toEqual([
    { raw: "I'm", normalized: 'i am', hint: 'I··', length: 3, prefix: '"', suffix: '' },
    { raw: 'learning', normalized: 'learning', hint: 'l······', length: 8, prefix: '', suffix: ',"' },
    { raw: '你', normalized: '你', hint: '你', length: 1, prefix: '', suffix: '' },
    { raw: '好', normalized: '好', hint: '好', length: 1, prefix: '', suffix: '!' },
  ])
  expect(extractWords("I'm learning, 你好!")).toEqual(["I'm", 'learning', '你', '好'])
})

it('grades individual word slots accurately', () => {
  const slots = wordSlots("Don't worry about 20 words")
  expect(gradeSlots(slots, ['dont', 'worry', '', 'twenty', 'word'])).toEqual({
    score: 60,
    statuses: ['correct', 'correct', 'missing', 'correct', 'wrong'],
    correctCount: 3,
    wrongCount: 1,
    missingCount: 1,
  })
  expect(gradeSlots(slots, ["don't", 'worry', 'about', '20', 'words']).score).toBe(100)
})
