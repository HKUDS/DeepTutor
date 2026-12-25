/**
 * Chord charts written as text, turned into MusicXML.
 *
 * A tutor can write a progression the way a jazz book prints it and have it
 * drawn as slash notation with chord symbols:
 *
 *     title: Tritone cadence
 *     D- | Db7 | C∆ | %
 *     G- Gb7 | F∆ | %
 *
 * One line is one system. `|` separates bars and chords inside a bar share
 * it evenly. A line without `|` is read the way printed grids work: every
 * chord is a bar of its own. `%` repeats the bar before it. A line may start
 * with a name and a colon (`Long: E- A7 | D- G7 | C∆`); the name is printed
 * above the first bar of that line.
 *
 * Nothing is inferred: a symbol that cannot be read is reported, not guessed.
 */

export interface ChartChord {
  symbol: string
  /** Beat inside the bar where the chord starts, counted from 0. */
  beat: number
}

export interface ChartBar {
  chords: ChartChord[]
  /** True when the bar was written as `%`. */
  repeat: boolean
  /** True when this bar starts a new line in the source. */
  newSystem: boolean
  /** Name written before the line, as in `Long: E- A7 | D- G7`. */
  label?: string
}

export interface ChordChart {
  title: string
  beats: number
  bars: ChartBar[]
  errors: string[]
}

interface ParsedSymbol {
  step: string
  alter: number
  kind: string
  text: string
  /** Altered or added notes after the chord number, as in `7+9` or `7b9`. */
  degrees: { value: number; alter: number }[]
  bass: { step: string; alter: number } | null
}

const HEADER = /^(title|time)\s*:\s*(.*)$/i
const LABEL = /^([^|:]{1,40}):\s*(\S.*)$/
const SYMBOL =
  /^([A-G])([#b♯♭]?)((?:-∆|-Δ|m∆|mΔ|mM|mMaj|maj|min|dim|aug|sus|∆|Δ|\^|-|–|m|M|ø|°|o|\+)?)((?:\d{1,2})?(?:[#b♯♭+-]\d{1,2})*)(?:\/([A-G])([#b♯♭]?))?$/

function alterOf(mark: string): number {
  if (mark === '#' || mark === '♯') return 1
  if (mark === 'b' || mark === '♭') return -1
  return 0
}

function kindOf(quality: string, extension: string): string {
  const number = /^\d{1,2}/.exec(extension)?.[0] ?? ''
  switch (quality) {
    // Minor with a major seventh, Cork's "at rest" sad chord.
    case '-∆':
    case '-Δ':
    case 'm∆':
    case 'mΔ':
    case 'mM':
    case 'mMaj':
      return 'major-minor'
    case '∆':
    case 'Δ':
    case '^':
    case 'maj':
    case 'M':
      if (number === '9') return 'major-ninth'
      if (number === '6') return 'major-sixth'
      return 'major-seventh'
    case '-':
    case '–':
    case 'm':
    case 'min':
      if (number === '6') return 'minor-sixth'
      if (number === '9') return 'minor-ninth'
      if (number === '11') return 'minor-11th'
      return number ? 'minor-seventh' : 'minor'
    case 'ø':
      return 'half-diminished'
    case '°':
    case 'o':
    case 'dim':
      return number === '7' ? 'diminished-seventh' : 'diminished'
    case '+':
    case 'aug':
      return number === '7' ? 'augmented-seventh' : 'augmented'
    case 'sus':
      return number === '2' ? 'suspended-second' : 'suspended-fourth'
    default:
      if (number === '6') return 'major-sixth'
      if (number === '7') return 'dominant'
      if (number === '9') return 'dominant-ninth'
      if (number === '11') return 'dominant-11th'
      if (number === '13') return 'dominant-13th'
      return 'major'
  }
}

/**
 * Lookalike characters are common in typed and model-written charts: a real
 * minus sign for the minor dash, a Greek delta or a triangle for major seven.
 */
function normalizeSymbol(symbol: string): string {
  return symbol
    .trim()
    .replace(/[\u2212\u2010\u2011\u2012\u2013\u2014]/g, '-')
    .replace(/[\u0394\u25B3\u25B5]/g, '\u2206')
    .replace(/[\u00BA\u02DA]/g, '\u00B0')
    .replace(/\u00D8/g, '\u00F8')
}

export function parseChordSymbol(symbol: string): ParsedSymbol | null {
  const match = SYMBOL.exec(normalizeSymbol(symbol))
  if (!match) return null
  const [, step, mark, quality, extension, bassStep, bassMark] = match
  return {
    step,
    alter: alterOf(mark),
    kind: kindOf(quality, extension),
    text: `${quality}${extension}`,
    degrees: [...extension.matchAll(/([#b♯♭+-])(\d{1,2})/g)].map(degree => ({
      value: Number(degree[2]),
      alter: degree[1] === 'b' || degree[1] === '♭' || degree[1] === '-' ? -1 : 1,
    })),
    bass: bassStep ? { step: bassStep, alter: alterOf(bassMark ?? '') } : null,
  }
}

export function parseChordChart(source: string): ChordChart {
  const chart: ChordChart = { title: '', beats: 4, bars: [], errors: [] }
  const lines = source.split(/\r?\n/)
  for (let index = 0; index < lines.length; index += 1) {
    let line = lines[index].trim()
    if (!line) continue
    const header = HEADER.exec(line)
    if (header && chart.bars.length === 0) {
      const value = header[2].trim()
      if (header[1].toLowerCase() === 'title') {
        chart.title = value
      } else {
        const time = /^(\d{1,2})\s*\/\s*4$/.exec(value)
        if (time && Number(time[1]) > 0) chart.beats = Number(time[1])
        else chart.errors.push(`Line ${index + 1}: only n/4 time is supported.`)
      }
      continue
    }
    const labelled = LABEL.exec(line)
    let label = labelled ? labelled[1].trim() : ''
    if (labelled) line = labelled[2].trim()
    const groups = line.includes('|')
      ? line
          .replace(/^\|+|\|+$/g, '')
          .split('|')
          .map(bar => bar.trim().split(/\s+/).filter(Boolean))
      : line.split(/\s+/).map(token => [token])
    let first = true
    for (const tokens of groups) {
      if (tokens.length === 0) continue
      const repeat = tokens.length === 1 && tokens[0] === '%'
      const chords: ChartChord[] = []
      if (!repeat) {
        if (tokens.length > chart.beats) {
          chart.errors.push(
            `Line ${index + 1}: ${tokens.length} chords do not fit a bar of ${chart.beats} beats.`
          )
          continue
        }
        let readable = true
        tokens.forEach((symbol, position) => {
          if (!parseChordSymbol(symbol)) {
            chart.errors.push(`Line ${index + 1}: "${symbol}" is not a chord symbol.`)
            readable = false
          }
          chords.push({
            symbol,
            beat: Math.floor((position * chart.beats) / tokens.length),
          })
        })
        if (!readable) continue
      }
      const bar: ChartBar = { chords, repeat, newSystem: first && chart.bars.length > 0 }
      if (label) bar.label = label
      chart.bars.push(bar)
      label = ''
      first = false
    }
  }
  if (chart.bars.length === 0 && chart.errors.length === 0) {
    chart.errors.push('The chart has no chords.')
  }
  return chart
}

function escapeXml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function harmonyXml(symbol: string): string {
  const parsed = parseChordSymbol(symbol)
  if (!parsed) return ''
  const alter = (value: number, tag: string) => (value ? `<${tag}>${value}</${tag}>` : '')
  const degrees = parsed.degrees
    .map(
      degree =>
        `<degree><degree-value>${degree.value}</degree-value>` +
        `<degree-alter>${degree.alter}</degree-alter><degree-type>add</degree-type></degree>`
    )
    .join('')
  const bass = parsed.bass
    ? `<bass><bass-step>${parsed.bass.step}</bass-step>${alter(parsed.bass.alter, 'bass-alter')}</bass>`
    : ''
  return (
    `<harmony><root><root-step>${parsed.step}</root-step>${alter(parsed.alter, 'root-alter')}</root>` +
    `<kind text="${escapeXml(parsed.text)}">${parsed.kind}</kind>${bass}${degrees}</harmony>`
  )
}

const SLASH =
  '<note><pitch><step>B</step><octave>4</octave></pitch><duration>1</duration>' +
  '<voice>1</voice><type>quarter</type><stem>none</stem><notehead>slash</notehead></note>'

/** MusicXML for a chart. Bars written as `%` are drawn as empty slash bars. */
export function chordChartToMusicXml(chart: ChordChart): string {
  const measures = chart.bars.map((bar, index) => {
    const starts = new Map(bar.chords.map(chord => [chord.beat, chord.symbol]))
    let body = ''
    if (index === 0) {
      body +=
        `<attributes><divisions>1</divisions><key><fifths>0</fifths></key>` +
        `<time><beats>${chart.beats}</beats><beat-type>4</beat-type></time>` +
        `<clef><sign>G</sign><line>2</line></clef></attributes>`
    } else if (bar.newSystem) {
      body += `<print new-system="yes"/>`
    }
    if (bar.label) {
      body +=
        `<direction placement="above"><direction-type>` +
        `<words font-style="italic">${escapeXml(bar.label)}</words>` +
        `</direction-type></direction>`
    }
    for (let beat = 0; beat < chart.beats; beat += 1) {
      const symbol = starts.get(beat)
      if (symbol) body += harmonyXml(symbol)
      body += SLASH
    }
    return `<measure number="${index + 1}">${body}</measure>`
  })
  const title = chart.title ? `<work><work-title>${escapeXml(chart.title)}</work-title></work>` : ''
  return (
    `<?xml version="1.0" encoding="UTF-8"?>` +
    `<score-partwise version="4.0">${title}` +
    `<part-list><score-part id="P1"><part-name></part-name></score-part></part-list>` +
    `<part id="P1">${measures.join('')}</part></score-partwise>`
  )
}
