export type WordSlot = {
  raw: string
  normalized: string
  hint: string
  length: number
  isCjk: boolean
  prefix: string
  suffix: string
}

const contractions = new Map(Object.entries({
  "i'm": 'i am', "you're": 'you are', "we're": 'we are', "they're": 'they are',
  "can't": 'can not', cannot: 'can not', "won't": 'will not', "let's": 'let us',
  dont: 'do not', doesnt: 'does not', didnt: 'did not',
}))
const numbers = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split(' ')

const CJK_CHAR_PATTERN = /^[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]$/u
const WORD_PATTERN = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]|(?:(?![\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}])[\p{L}\p{M}\p{N}])+(?:['’][\p{L}\p{M}\p{N}]+)*/gu

function normalizeWord(raw: string) {
  const key = raw.normalize('NFKC').toLowerCase().replaceAll('’', "'")
  return contractions.get(key)
    ?? (/^([0-9]|1[0-9]|20)$/.test(key) ? numbers[Number(key)] : undefined)
    ?? key.replace(/n't$/, ' not').replace(/'ve$/, ' have').replace(/'ll$/, ' will')
}

export function isCjkChar(text: string): boolean {
  return CJK_CHAR_PATTERN.test(text)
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
      isCjk: isCjkChar(raw),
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
