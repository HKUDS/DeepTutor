import type { SchemaWritingAnnotation } from '@/contracts/generated/api'

type UnchangedSpan = { start: number; end: number; offset: number }
export type TrackedAnnotation = SchemaWritingAnnotation & { reviewedQuote?: string; reviewIndex?: number }

export function trackReviewAnnotations(annotations: readonly SchemaWritingAnnotation[]): readonly TrackedAnnotation[] {
  return annotations.map((annotation, reviewIndex) => ({ ...annotation, reviewIndex }))
}
const word = /^[\p{L}\p{M}\p{N}'’\p{Pd}]+$/u
const wordStart = /^[\p{L}\p{M}\p{N}'’\p{Pd}]+/u
const wordEnd = /[\p{L}\p{M}\p{N}'’\p{Pd}]+$/u
const normalize = (text: string) => text.normalize('NFC').trim().replace(/\s+/g, ' ')

/** Recognize one typo: an insertion, deletion, substitution or adjacent swap. */
function looksLikeSameWord(value: string, suggestion: string): boolean {
  const a = Array.from(value)
  const b = Array.from(suggestion)
  if (Math.min(a.length, b.length) < 2 || Math.abs(a.length - b.length) > 1) return false
  let i = 0
  while (i < a.length && i < b.length && a[i] === b[i]) i++
  const tail = (chars: string[], from: number) => chars.slice(from).join('')
  if (a.length === b.length) {
    return tail(a, i + 1) === tail(b, i + 1) ||
      (a[i] === b[i + 1] && a[i + 1] === b[i] && tail(a, i + 2) === tail(b, i + 2))
  }
  return tail(a, i + Number(a.length > b.length)) ===
    tail(b, i + Number(b.length > a.length))
}

export function isVisibleAnnotation(annotation: TrackedAnnotation): boolean {
  if (annotation.start >= annotation.end) return false
  if (annotation.kind === 'grammar') return annotation.quote !== annotation.replacement
  const value = normalize(annotation.quote)
  const suggestion = normalize(annotation.replacement)
  return value !== suggestion && (
    value === normalize(annotation.reviewedQuote ?? annotation.quote) ||
    (word.test(value) && word.test(suggestion) && looksLikeSameWord(value, suggestion))
  )
}

/** A correction can keep every original character while adding a prefix or suffix. */
function grammarReplacementApplied(before: string, after: string, annotation: TrackedAnnotation, mappedStart: number): boolean {
  const quote = before.slice(annotation.start, annotation.end)
  const replacement = annotation.replacement
  if (!quote || quote === replacement) return false
  for (let offset = replacement.indexOf(quote); offset >= 0; offset = replacement.indexOf(quote, offset + 1)) {
    const start = mappedStart - offset
    const end = start + replacement.length
    if (start < 0 || after.slice(start, end) !== replacement) continue
    if (before.slice(Math.max(0, annotation.start - offset), annotation.start - offset + replacement.length) === replacement) continue
    // Avoid interpreting a partially corrected word such as "appless" as "apples".
    if (wordStart.test(replacement) && !wordEnd.test(before.slice(0, annotation.start)) && wordEnd.test(after.slice(0, start))) continue
    if (wordEnd.test(replacement) && !wordStart.test(before.slice(annotation.end)) && wordStart.test(after.slice(end))) continue
    return true
  }
  return false
}

/** Positions and lengths are in UTF-16 units, like textarea selections. */
export function remapDraftAnnotations(
  before: string, after: string, annotations: readonly TrackedAnnotation[],
): readonly TrackedAnnotation[] {
  if (before === after || annotations.length === 0) return annotations

  let prefix = 0
  while (prefix < before.length && prefix < after.length && before[prefix] === after[prefix]) prefix++
  let suffix = 0
  while (suffix < before.length - prefix && suffix < after.length - prefix
    && before[before.length - 1 - suffix] === after[after.length - 1 - suffix]) suffix++

  const oldMiddle = before.slice(prefix, before.length - suffix)
  const newMiddle = after.slice(prefix, after.length - suffix)
  const spans: UnchangedSpan[] = []
  function keep(start: number, end: number, offset: number) {
    if (start === end) return
    const previous = spans.at(-1)
    if (previous?.end === start && previous.offset === offset) previous.end = end
    else spans.push({ start, end, offset })
  }
  keep(0, prefix, 0)
  // Undo and re-opening a draft can change several passages at once. Bound the
  // comparison for a large rewrite so it never blocks typing on a long draft.
  const columns = newMiddle.length + 1
  if (oldMiddle.length && newMiddle.length && (oldMiddle.length + 1) * columns <= 1_000_000) {
    const lengths = new Uint16Array((oldMiddle.length + 1) * columns)
    for (let i = oldMiddle.length - 1; i >= 0; i--) {
      for (let j = newMiddle.length - 1; j >= 0; j--) {
        lengths[i * columns + j] = oldMiddle[i] === newMiddle[j]
          ? 1 + lengths[(i + 1) * columns + j + 1]
          : Math.max(lengths[(i + 1) * columns + j], lengths[i * columns + j + 1])
      }
    }
    let i = 0
    let j = 0
    while (i < oldMiddle.length && j < newMiddle.length) {
      if (oldMiddle[i] === newMiddle[j]) {
        keep(prefix + i, prefix + i + 1, j - i)
        i++
        j++
      } else if (lengths[(i + 1) * columns + j] >= lengths[i * columns + j + 1]) {
        i++
      } else {
        j++
      }
    }
  }
  keep(before.length - suffix, before.length, after.length - before.length)

  const mapped = annotations.flatMap(annotation => {
    const span = spans.find(({ start, end }) => start <= annotation.start && annotation.end <= end)
    if (annotation.kind === 'grammar') {
      if (!span || grammarReplacementApplied(before, after, annotation, annotation.start + span.offset)) return []
      return [{ ...annotation, start: annotation.start + span.offset, end: annotation.end + span.offset }]
    }
    const reviewedQuote = annotation.reviewedQuote ?? annotation.quote

    let start: number
    let end: number
    if (span && annotation.start < annotation.end) {
      start = annotation.start + span.offset
      end = annotation.end + span.offset
    } else {
      const left = spans.findLast(span => span.start < annotation.start)
      const right = spans.find(span => span.end > annotation.end)
      const oldStart = left ? Math.min(annotation.start, left.end) : 0
      const oldEnd = right ? Math.max(annotation.end, right.start) : before.length
      // Only keep a changed spelling mark when the replacement can be
      // attributed to that word, rather than to a larger rewritten passage.
      if (normalize(before.slice(oldStart, oldEnd)) !== normalize(before.slice(annotation.start, annotation.end))) return []
      start = oldStart + (left?.offset ?? 0)
      end = oldEnd + (right?.offset ?? after.length - before.length)
      const candidate = after.slice(start, end)
      start += candidate.length - candidate.trimStart().length
      end -= candidate.length - candidate.trimEnd().length
      // Keep the location when a learner deletes the word before retyping it.
      // This anchor still carries the previous review's proposed spelling.
      if (start >= end) return [{ ...annotation, reviewedQuote, quote: '', start, end: start, explanation: '' }]
    }

    const oldWord = before.slice(annotation.start, annotation.end)
    if (word.test(oldWord)) {
      // Insertions immediately next to a mark may complete or extend the word.
      // Expand on a side only when that side was a word boundary in the old draft.
      if (!wordEnd.test(before.slice(0, annotation.start))) {
        start -= after.slice(0, start).match(wordEnd)?.[0].length ?? 0
      }
      if (!wordStart.test(before.slice(annotation.end))) {
        end += after.slice(end).match(wordStart)?.[0].length ?? 0
      }
    }
    const quote = after.slice(start, end)
    if (!span && !word.test(quote) && normalize(quote) !== normalize(annotation.replacement)) return []
    // Resolved spelling marks are hidden by the editor, but must still be
    // tracked so editing the same word again can show the original suggestion.
    return [{ ...annotation, reviewedQuote, quote, start, end, explanation: quote === annotation.quote ? annotation.explanation : '' }]
  })
  // Expanded words can meet an existing mark when two words are joined.
  // The overlay renders non-overlapping ranges only.
  const result: TrackedAnnotation[] = []
  for (const mark of mapped.sort((a, b) => a.start - b.start || b.end - a.end)) {
    if ((result.at(-1)?.end ?? 0) <= mark.start) result.push(mark)
  }
  return result
}
