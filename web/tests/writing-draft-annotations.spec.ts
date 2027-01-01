import { expect, it } from 'vitest'
import { remapDraftAnnotations } from '@/app/(shell)/(workspace)/learning/language/writing/draft-annotations'
import { excerptPreview } from '@/app/(shell)/(workspace)/learning/language/writing/writing-ranges'

it('removes a corrected grammar mark when reopening a draft with an added suffix', () => {
  const before = 'I eat apple. She go home.'
  const annotations = [
    { kind: 'grammar' as const, start: 6, end: 11, quote: 'apple', replacement: 'apples', explanation: 'Plural.' },
    { kind: 'grammar' as const, start: 17, end: 19, quote: 'go', replacement: 'goes', explanation: 'Singular.' },
  ]
  expect(remapDraftAnnotations(before, 'I eat apples. She go home.', annotations)).toEqual([
    { ...annotations[1], start: 18, end: 20 },
  ])
  expect(remapDraftAnnotations(before, 'I eat appless. She go home.', annotations).map(mark => mark.quote)).toEqual(['apple', 'go'])
})

it('keeps both ends of a long excerpt in its preview', () => {
  const text = 'Beginning of the paragraph. '.repeat(5) + 'The final sentence stays visible.'
  const preview = excerptPreview(text)
  expect(preview).toMatch(/^Beginning of the paragraph\..* … .*The final sentence stays visible\.$/u)
  expect(Array.from(preview).length).toBeLessThanOrEqual(88)
  expect(excerptPreview('  Short\nparagraph.  ')).toBe('Short paragraph.')
})
