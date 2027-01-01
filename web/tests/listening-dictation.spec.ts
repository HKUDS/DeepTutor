import { expect, it } from 'vitest'
import { extractWords, gradeSlots, isCjkChar, wordSlots } from '@/app/(shell)/(workspace)/learning/language/listening/dictation'

it('extracts word slots with first-character hints, CJK flag, and surrounding punctuation', () => {
  expect(wordSlots('"I\'m learning," 你好!')).toEqual([
    { raw: "I'm", normalized: 'i am', hint: 'I··', length: 3, isCjk: false, prefix: '"', suffix: '' },
    { raw: 'learning', normalized: 'learning', hint: 'l······', length: 8, isCjk: false, prefix: '', suffix: ',"' },
    { raw: '你', normalized: '你', hint: '你', length: 1, isCjk: true, prefix: '', suffix: '' },
    { raw: '好', normalized: '好', hint: '好', length: 1, isCjk: true, prefix: '', suffix: '!' },
  ])
  expect(extractWords("I'm learning, 你好!")).toEqual(["I'm", 'learning', '你', '好'])
})

it('marks only CJK single-character slots with isCjk, not single-letter English words or digits', () => {
  const slots = wordSlots('I saw a 2-word 你好')
  expect(slots.map(s => [s.raw, s.isCjk])).toEqual([
    ['I', false],
    ['saw', false],
    ['a', false],
    ['2', false],
    ['word', false],
    ['你', true],
    ['好', true],
  ])
  expect(isCjkChar('I')).toBe(false)
  expect(isCjkChar('a')).toBe(false)
  expect(isCjkChar('2')).toBe(false)
  expect(isCjkChar('你')).toBe(true)
  expect(isCjkChar('あ')).toBe(true)
})

it('grades individual word slots accurately across contractions, numbers, and missing slots', () => {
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
