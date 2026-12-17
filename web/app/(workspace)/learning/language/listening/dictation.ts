export type Mark = { start: number; end: number; kind: 'wrong' | 'extra' | 'missing' }

export type WordSlot = {
  raw: string
  normalized: string
  hint: string
  length: number
  prefix: string
  suffix: string
}

type Token = { start: number; end: number; word: string; raw: string }

const contractions = new Map(Object.entries({
  "i'm": 'i am', "you're": 'you are', "we're": 'we are', "they're": 'they are',
  "can't": 'can not', cannot: 'can not', "won't": 'will not', "let's": 'let us',
  dont: 'do not', doesnt: 'does not', didnt: 'did not',
}))
const numbers = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split(' ')

const WORD_PATTERN = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]|(?:(?![\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}])[\p{L}\p{M}\p{N}])+(?:['’][\p{L}\p{M}\p{N}]+)*/gu

function normalizeWord(raw: string) {
  const key = raw.normalize('NFKC').toLowerCase().replaceAll('’', "'")
  return contractions.get(key)
    ?? (/^([0-9]|1[0-9]|20)$/.test(key) ? numbers[Number(key)] : undefined)
    ?? key.replace(/n't$/, ' not').replace(/'ve$/, ' have').replace(/'ll$/, ' will')
}

function tokenize(text: string) {
  const result: Token[] = []
  for (const match of text.matchAll(WORD_PATTERN)) {
    const raw = match[0]
    const normalized = normalizeWord(raw)
    for (const word of normalized.split(' ')) {
      result.push({ word, raw, start: match.index, end: match.index + raw.length })
    }
  }
  return result
}

export type SlotStatus = 'idle' | 'correct' | 'wrong' | 'missing'

export function isSlotMatch(slot: WordSlot, input: string): boolean {
  const words = extractWords(input)
  if (!words.length) return false
  const normalizedInput = words.map(normalizeWord).join(' ')
  return normalizedInput === slot.normalized
}

export function gradeSlots(slots: readonly WordSlot[], values: readonly string[]): {
  score: number
  statuses: SlotStatus[]
  correctCount: number
  wrongCount: number
  missingCount: number
} {
  let correctCount = 0
  let wrongCount = 0
  let missingCount = 0
  const statuses: SlotStatus[] = slots.map((slot, i) => {
    const val = (values[i] ?? '').trim()
    if (!val) {
      missingCount++
      return 'missing'
    }
    if (isSlotMatch(slot, val)) {
      correctCount++
      return 'correct'
    }
    wrongCount++
    return 'wrong'
  })
  const errors = wrongCount + missingCount
  const score = errors
    ? Math.max(0, Math.min(99, Math.round(100 * (correctCount / (slots.length || 1)))))
    : 100
  return { score, statuses, correctCount, wrongCount, missingCount }
}

export function extractWords(text: string): string[] {
  const words: string[] = []
  for (const match of text.matchAll(WORD_PATTERN)) {
    words.push(match[0])
  }
  return words
}

export function wordSlots(answer: string): WordSlot[] {
  const matches = Array.from(answer.matchAll(WORD_PATTERN))
  if (!matches.length) return []
  const slots: WordSlot[] = matches.map(match => {
    const raw = match[0]
    const chars = Array.from(raw)
    const hint = chars.length <= 1 ? raw : chars[0] + '·'.repeat(Math.min(chars.length - 1, 6))
    return {
      raw,
      normalized: normalizeWord(raw),
      hint,
      length: chars.length,
      prefix: '',
      suffix: '',
    }
  })

  // Attach leading/between/trailing punctuation so sentence rhythm stays visible without interfering with input.
  const firstStart = matches[0].index ?? 0
  slots[0].prefix = answer.slice(0, firstStart).trim()

  for (let i = 0; i < matches.length - 1; i++) {
    const end = (matches[i].index ?? 0) + matches[i][0].length
    const nextStart = matches[i + 1].index ?? end
    const between = answer.slice(end, nextStart)
    if (!between.trim()) continue
    const spaceIdx = between.search(/\s/)
    if (spaceIdx >= 0) {
      slots[i].suffix = between.slice(0, spaceIdx).trim()
      slots[i + 1].prefix = between.slice(spaceIdx).trim()
    } else {
      slots[i].suffix = between.trim()
    }
  }

  const last = matches[matches.length - 1]
  const lastEnd = (last.index ?? 0) + last[0].length
  slots[slots.length - 1].suffix = answer.slice(lastEnd).trim()

  return slots
}

function computeDistance(expected: Token[], actual: Token[]) {
  const i = expected.length
  const j = actual.length
  // Bound memory for unusually large pasted text or malformed subtitle files.
  if ((i + 1) * (j + 1) > 2_000_000) return null
  const distance = Array.from({ length: i + 1 }, () => new Uint32Array(j + 1))
  for (let x = 0; x <= i; x++) {
    for (let y = 0; y <= j; y++) {
      distance[x][y] = !x || !y ? x + y :
        expected[x - 1].word === actual[y - 1].word ? distance[x - 1][y - 1] :
          1 + Math.min(distance[x - 1][y - 1], distance[x - 1][y], distance[x][y - 1])
    }
  }
  return distance
}

// Backtrack minimum word edits, keeping offsets in the learner's original text.
export function grade(answer: string, draft: string) {
  const expected = tokenize(answer)
  const actual = tokenize(draft)
  const distance = computeDistance(expected, actual)
  if (!distance) return null
  let i = expected.length
  let j = actual.length
  const errors = distance[i][j]
  const score = errors ? Math.max(0, Math.min(99, Math.round(100 * (1 - errors / (i || 1))))) : 100
  const marks: Mark[] = []
  while (i || j) {
    if (i && j && expected[i - 1].word === actual[j - 1].word) {
      i--
      j--
    } else if (i && distance[i][j] === distance[i - 1][j] + 1) {
      const pos = actual[j]?.start ?? draft.length
      marks.push({ start: pos, end: pos, kind: 'missing' })
      i--
    } else {
      const extra = distance[i][j] === distance[i][j - 1] + 1
      const { start, end } = actual[--j]
      if (!extra) i--
      marks.push({ start, end, kind: extra ? 'extra' : 'wrong' })
    }
  }
  return { score, marks: marks.reverse() }
}

// Keep feedback outside the edited span without grading new input.
export function remainingMarks(marks: Mark[], checked: string, draft: string) {
  if (checked === draft) return marks
  let start = 0
  let end = checked.length
  const shift = draft.length - end
  while (start < end && checked[start] === draft[start]) start++
  while (end > start && end + shift > start && checked[end - 1] === draft[end + shift - 1]) end--
  return marks.flatMap(mark => {
    if (mark.end < start) return [mark]
    if (mark.start > end) return [{ ...mark, start: mark.start + shift, end: mark.end + shift }]
    return []
  })
}
