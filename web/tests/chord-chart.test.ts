import test from 'node:test'
import assert from 'node:assert/strict'
import { chordChartToMusicXml, parseChordChart, parseChordSymbol } from '../lib/music/chord-chart'

test('a printed grid row without bar lines is one chord per bar', () => {
  const chart = parseChordChart('D- Db7 C∆ %')
  assert.deepEqual(chart.errors, [])
  assert.equal(chart.bars.length, 4)
  assert.deepEqual(
    chart.bars.map(bar => bar.chords.map(chord => chord.symbol)),
    [['D-'], ['Db7'], ['C∆'], []]
  )
  assert.equal(chart.bars[3].repeat, true)
})

test('bar lines let chords share a bar evenly', () => {
  const chart = parseChordChart('title: Turnaround\nE- A7 | D- G7\nC∆ | %')
  assert.equal(chart.title, 'Turnaround')
  assert.deepEqual(chart.bars[0].chords, [
    { symbol: 'E-', beat: 0 },
    { symbol: 'A7', beat: 2 },
  ])
  assert.deepEqual(
    chart.bars.map(bar => bar.newSystem),
    [false, false, true, false]
  )
})

test('chord qualities map to MusicXML kinds and keep their spelling', () => {
  const kinds = (symbol: string) => parseChordSymbol(symbol)?.kind
  assert.equal(kinds('D-'), 'minor')
  assert.equal(kinds('D-7'), 'minor-seventh')
  assert.equal(kinds('G7'), 'dominant')
  assert.equal(kinds('C∆'), 'major-seventh')
  assert.equal(kinds('Bø'), 'half-diminished')
  assert.equal(kinds('C#°'), 'diminished')
  assert.equal(kinds('C-∆'), 'major-minor')
  assert.equal(kinds('CmM7'), 'major-minor')
  // Lookalikes: minus sign, en dash, Greek delta, triangle, ordinal, capital Ø.
  assert.equal(kinds('C\u2212\u0394'), 'major-minor')
  assert.equal(kinds('D\u2013'), 'minor')
  assert.equal(kinds('C\u25B3'), 'major-seventh')
  assert.equal(kinds('B\u00D8'), 'half-diminished')
  assert.equal(kinds('C#\u00BA'), 'diminished')
  assert.equal(kinds('F'), 'major')
  assert.equal(kinds('E7+9'), 'dominant')
  assert.deepEqual(parseChordSymbol('Bb7/D')?.bass, { step: 'D', alter: 0 })
  assert.equal(parseChordSymbol('Eb∆')?.alter, -1)
  assert.equal(parseChordSymbol('E7+9')?.text, '7+9')
  assert.deepEqual(parseChordSymbol('E7+9')?.degrees, [{ value: 9, alter: 1 }])
  assert.deepEqual(parseChordSymbol('G7b9')?.degrees, [{ value: 9, alter: -1 }])
  assert.match(
    chordChartToMusicXml(parseChordChart('E7+9 A-')),
    /<degree><degree-value>9<\/degree-value><degree-alter>1<\/degree-alter><degree-type>add<\/degree-type><\/degree>/
  )
})

test('unreadable symbols are reported and never guessed', () => {
  const chart = parseChordChart('D- | H7 | C∆')
  assert.equal(chart.bars.length, 2)
  assert.match(chart.errors[0], /"H7" is not a chord symbol/)
  assert.match(parseChordChart('').errors[0], /no chords/)
  assert.match(parseChordChart('C D E F G | C').errors[0], /5 chords do not fit a bar of 4 beats/)
})

test('MusicXML carries one harmony per chord and a full bar of slashes', () => {
  const xml = chordChartToMusicXml(
    parseChordChart('title: Tritone <cadence>\nD- | Db7 | C∆ | %\nG- Gb7 | F∆')
  )
  assert.equal(xml.match(/<measure /g)?.length, 6)
  assert.equal(xml.match(/<harmony>/g)?.length, 6)
  assert.equal(xml.match(/<notehead>slash<\/notehead>/g)?.length, 24)
  assert.equal(xml.match(/<print new-system="yes"\/>/g)?.length, 1)
  assert.match(xml, /<work-title>Tritone &lt;cadence&gt;<\/work-title>/)
  assert.match(
    xml,
    /<root-step>D<\/root-step><root-alter>-1<\/root-alter><\/root><kind text="7">dominant<\/kind>/
  )
})

test('a line may start with a name and a colon', () => {
  const chart = parseChordChart(
    ['Two-goes:   D– G7 | D– G7 | C∆ | % |', 'Rainy:      E– E♭o | D– G7 | C∆ | % |'].join('\n')
  )
  assert.deepEqual(chart.errors, [])
  assert.equal(chart.bars.length, 8)
  assert.equal(chart.bars[0].label, 'Two-goes')
  assert.equal(chart.bars[1].label, undefined)
  assert.equal(chart.bars[4].label, 'Rainy')
  assert.equal(chart.bars[4].newSystem, true)
  const xml = chordChartToMusicXml(chart)
  assert.match(xml, /<words font-style="italic">Two-goes<\/words>/)
  assert.match(
    xml,
    /<root-step>E<\/root-step><root-alter>-1<\/root-alter><\/root><kind text="o">diminished/
  )
})

test('a title header still works before named lines', () => {
  const chart = parseChordChart('title: Cadences\nLong: E- A7 | D- G7 | C∆')
  assert.equal(chart.title, 'Cadences')
  assert.equal(chart.bars[0].label, 'Long')
})
