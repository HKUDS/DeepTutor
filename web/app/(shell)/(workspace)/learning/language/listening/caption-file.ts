import type { SchemaImportedCaptionCue as ImportedCaptionCue } from '@/contracts/generated/api'

const VTT_TIME = /^(?:(\d{2,}):)?([0-5]\d):([0-5]\d)\.(\d{3})$/
const SRT_TIME = /^(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})$/
const TIMING_LINE = /^(\S+)[ \t]+-->[ \t]+(\S+)(?:[ \t]+.*)?$/
const CAPTION_SCRIPTS = [
  /\p{Script=Latin}/gu,
  /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/gu,
  /\p{Script=Hangul}/gu,
  /\p{Script=Cyrillic}/gu,
  /\p{Script=Greek}/gu,
  /\p{Script=Arabic}/gu,
  /\p{Script=Hebrew}/gu,
  /\p{Script=Devanagari}/gu,
  /\p{Script=Thai}/gu,
]
const TEXT_ENTITIES: Readonly<Record<string, string>> = {
  amp: '&',
  apos: "'",
  gt: '>',
  lrm: '\u200e',
  lt: '<',
  nbsp: '\u00a0',
  quot: '"',
  rlm: '\u200f',
}

function predominantScript(line: string) {
  const letters = line.match(/\p{L}/gu) ?? []
  const text = letters.join('')
  return CAPTION_SCRIPTS.findIndex(script => (text.match(script)?.length ?? 0) * 2 > letters.length)
}

/** Identify a single change of script between the source lines and a following translation. */
export function splitCaptionTranslation(text: string) {
  const lines = text.split(/\r?\n/)
  if (lines.length < 2) return null

  const scripts = lines.map(predominantScript)
  const sourceScript = scripts.find(script => script !== -1)
  const translationIndex = scripts.findIndex(script => script !== -1 && script !== sourceScript)
  if (translationIndex === -1) return null

  const translationScript = scripts[translationIndex]
  if (scripts.slice(translationIndex + 1).some(script => script !== -1 && script !== translationScript)) return null

  return {
    original: lines.slice(0, translationIndex).join('\n'),
    translation: lines.slice(translationIndex).join('\n'),
  }
}

/** Return true when more than half of the letters in the text are Chinese Han characters. */
export function isPredominantlyChinese(text: string) {
  const letters = text.match(/\p{L}/gu) ?? []
  if (letters.length === 0) return false
  const hanCount = text.match(/\p{Script=Han}/gu)?.length ?? 0
  return hanCount * 2 > letters.length
}

function timestampSeconds(value: string, pattern: RegExp) {
  const match = pattern.exec(value)
  if (!match) return NaN
  const [, hours, minutes, seconds, milliseconds] = match
  return Number(hours ?? 0) * 3600 + Number(minutes) * 60 + Number(seconds) + Number(milliseconds) / 1000
}

function plainCaptionText(text: string) {
  return text
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/?(?:b|i|u|c|v|lang|ruby|rt|font)(?=[\s.>])[^<>\n]*>|<\d[\d:.]*>/gi, '')
    .replace(/&(#x[\da-f]+|#\d+|[a-z]+);/gi, (entity: string, name: string) => {
      if (name[0] !== '#') return Object.hasOwn(TEXT_ENTITIES, name) ? TEXT_ENTITIES[name] : entity
      const codePoint = /^#x/i.test(name) ? Number.parseInt(name.slice(2), 16) : Number(name.slice(1))
      return codePoint > 0 && codePoint <= 0x10ffff ? String.fromCodePoint(codePoint) : entity
    })
    .trim()
}

function parseCue(block: string, pattern: RegExp): ImportedCaptionCue | null {
  const lines = block.split('\n')
  const timingIndex = lines[0].includes('-->') ? 0 : 1
  const timing = TIMING_LINE.exec(lines[timingIndex]?.trim() ?? '')
  if (!timing) return null

  const start = timestampSeconds(timing[1], pattern)
  const end = timestampSeconds(timing[2], pattern)
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null

  const text = plainCaptionText(lines.slice(timingIndex + 1).join('\n'))
  return text ? { start_seconds: start, end_seconds: end, text } : null
}

export async function readCaptionFile(file: File): Promise<ImportedCaptionCue[]> {
  const isVtt = /\.vtt$/i.test(file.name)
  if (!isVtt && !/\.srt$/i.test(file.name)) throw new Error('Unsupported subtitle file')

  const buffer = await file.arrayBuffer()
  const bom = new Uint8Array(buffer, 0, Math.min(2, buffer.byteLength))
  let encoding = 'utf-8'
  if (!isVtt && bom[0] === 0xff && bom[1] === 0xfe) encoding = 'utf-16le'
  if (!isVtt && bom[0] === 0xfe && bom[1] === 0xff) encoding = 'utf-16be'
  const contents = new TextDecoder(encoding, { fatal: true }).decode(buffer).replace(/\r\n?/g, '\n')
  const blocks = contents.trimEnd().split(/\n(?:[ \t]*\n)+/)

  if (isVtt) {
    const header = blocks.shift()
    if (!/^WEBVTT(?:[ \t][^\n]*)?(?:\n|$)/.test(header ?? '')) {
      throw new Error('Missing WebVTT header')
    }
  }

  const cues: ImportedCaptionCue[] = []
  const pattern = isVtt ? VTT_TIME : SRT_TIME
  for (const block of blocks) {
    if (isVtt && /^(?:NOTE(?:[ \t]|\n|$)|(?:STYLE|REGION)[ \t]*(?:\n|$))/.test(block)) continue
    const cue = parseCue(block, pattern)
    if (cue) cues.push(cue)
  }

  if (cues.length === 0) throw new Error('No valid subtitle cues')
  return cues.sort((left, right) => left.start_seconds - right.start_seconds)
}
