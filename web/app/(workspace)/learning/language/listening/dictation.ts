export type Mark = { start: number; end: number; kind: 'wrong' | 'extra' | 'missing' }
type Token = { start: number; end: number; word: string }

const contractions = new Map(Object.entries({
  "i'm": 'i am', "you're": 'you are', "we're": 'we are', "they're": 'they are',
  "can't": 'can not', cannot: 'can not', "won't": 'will not', "let's": 'let us',
  dont: 'do not', doesnt: 'does not', didnt: 'did not',
}))
const numbers = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split(' ')

function tokenize(text: string) {
  const result: Token[] = []
  const words = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]|(?:(?![\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}])[\p{L}\p{M}\p{N}])+(?:['’][\p{L}\p{M}\p{N}]+)*/gu
  for (const match of text.matchAll(words)) {
    const raw = match[0]
    const key = raw.normalize('NFKC').toLowerCase().replaceAll('’', "'")
    const normalized = contractions.get(key) ?? (/^([0-9]|1[0-9]|20)$/.test(key) ? numbers[Number(key)] : undefined) ??
      key.replace(/n't$/, ' not').replace(/'ve$/, ' have').replace(/'ll$/, ' will')
    for (const word of normalized.split(' ')) {
      result.push({ word, start: match.index, end: match.index + raw.length })
    }
  }
  return result
}

// Backtrack minimum word edits, keeping offsets in the learner's original text.
export function grade(answer: string, draft: string) {
  const expected = tokenize(answer)
  const actual = tokenize(draft)
  let i = expected.length
  let j = actual.length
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
