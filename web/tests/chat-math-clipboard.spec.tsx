import { render } from '@testing-library/react'
import katex from 'katex'
import ReactMarkdown from 'react-markdown'
import rehypeKatex from 'rehype-katex'
import rehypeRaw from 'rehype-raw'
import remarkMath from 'remark-math'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import RichCodeBlock from '@/components/common/RichCodeBlock'
import RichMarkdownRenderer from '@/components/common/RichMarkdownRenderer'
import { getMarkdownMathPlugins, preloadMarkdownMath } from '@/components/common/markdown-math-loader'
import {
  CHAT_MATH_CLIPBOARD_TYPE,
  encodeChatMathSelection,
  readChatMathClipboard,
} from '@/lib/chat-math-clipboard'
import { textFromDomSelection } from '@/lib/selection-text'
import { rehypeDirAuto } from '@/lib/rehype-dir-auto'

const inline = (tex: string) => katex.renderToString(tex)
const multiline = '\\begin{aligned}a+b &= c \\\\\nc+d &= e\\end{aligned}'
const display = katex.renderToString(multiline, { displayMode: true })
const prismSettings = vi.hoisted(() => ({ lineNumbers: false, wrap: false }))
vi.mock('@/context/AppShellContext', () => ({
  useAppShell: () => ({
    codeBlockTheme: 'oneDark',
    codeBlockShowLineNumbers: prismSettings.lineNumbers,
    codeBlockWrapLongLines: prismSettings.wrap,
  }),
}))

function renderMath(html: string) {
  const root = document.createElement('div')
  root.className = 'md-renderer'
  root.dataset.clipboardFixture = ''
  root.innerHTML = html
  document.body.append(root)
  return root
}

function encode(range: Range) {
  const selection = document.getSelection()!
  selection.removeAllRanges()
  selection.addRange(range)
  const rich = encodeChatMathSelection(range, getMarkdownMathPlugins()?.renderToString)
  const plain = rich?.plain ?? textFromDomSelection(selection)
  const custom = rich?.custom ?? null
  return { plain, custom, blocks: decode(plain, custom) }
}

beforeAll(preloadMarkdownMath)

it('falls back when the KaTeX renderer is unavailable', () => {
  const root = renderMath(display)
  const range = document.createRange()
  range.selectNodeContents(root)
  expect(encodeChatMathSelection(range, undefined)).toBeNull()
})

function decode(plain: string, custom: string | null, extraTypes: string[] = []) {
  const transfer = {
    files: [],
    types: [...(plain ? ['text/plain'] : []), CHAT_MATH_CLIPBOARD_TYPE, ...extraTypes],
    getData: (type: string) => type === 'text/plain' ? plain : custom ?? '',
  } as unknown as DataTransfer
  return readChatMathClipboard(transfer)
}

it.each([
  ['<p align="right">Right aligned</p>', false],
  ['<p data-language="fr" lang="fr">Unknown language semantics</p>', false],
  ['<p class="highlight">Unknown formatting</p>', false],
  ['<p dir="auto" data-source-line="4">Known renderer metadata</p>', true],
  ['Markdown paragraph with $x^2$ and `a  b`.', true],
])('checks attributes in rendered Markdown %s', (paragraph, allowed) => {
  const { container } = render(<div className="md-renderer">
    <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeRaw, rehypeKatex, rehypeDirAuto]}>
      {paragraph + '\n\n$$\n' + multiline + '\n$$'}
    </ReactMarkdown>
  </div>)
  const root = container.firstElementChild!
  expect(root.querySelector('.katex-display')).not.toBeNull()
  const range = document.createRange()
  range.selectNodeContents(root)
  expect(Boolean(encode(range).custom)).toBe(allowed)
})

it('rejects extra attributes inside KaTeX instead of trusting its outer class', () => {
  const root = renderMath(display)
  const range = document.createRange()
  range.selectNodeContents(root)
  expect(encode(range).custom).not.toBeNull()
  root.querySelector('.katex-html')!.setAttribute('title', 'Added meaning')
  expect(encode(range).custom).toBeNull()
})

it('only normalizes genuinely empty style, not unrecognized declarations', () => {
  const root = renderMath(display)
  const range = document.createRange()
  range.selectNodeContents(root)
  root.querySelector('.katex-html')!.setAttribute('style', ' ')
  expect(encode(range).custom).not.toBeNull()
  const strut = root.querySelector('.strut')!
  strut.setAttribute('style', strut.getAttribute('style') + '; unknown-prop: paint')
  expect(encode(range).custom).toBeNull()
})

it.each([
  [String.raw`\sqrt{x}`, true],
  [String.raw`\widehat{AB}`, true],
  [String.raw`\overrightarrow{AB}`, true],
  [multiline, false],
  ['x^2', false],
])('copies ReactMarkdown KaTeX %s without changing TeX or adjacent code spaces', (formula, svg) => {
  const { container } = render(<div className="md-renderer">
    <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeKatex, rehypeDirAuto]}>
      {'Inline `a  b`.\n\n$$\n' + formula + '\n$$'}
    </ReactMarkdown>
  </div>)
  const root = container.firstElementChild!
  expect(Boolean(root.querySelector('svg'))).toBe(svg)
  const range = document.createRange()
  range.selectNodeContents(root)
  const result = encode(range)
  expect(result.plain).toBe('Inline a  b.\n\n$$' + formula + '$$')
  expect(result.blocks?.at(-1)).toEqual({ kind: 'displayMath', value: formula })
})

it.each([
  ['svg', 'xmlns', 'urn:wrong'],
  ['svg', 'aria-label', 'Different meaning'],
  ['path', 'style', 'fill: red'],
  ['path', 'style', 'not-a-style'],
])('rejects altered ReactMarkdown SVG %s %s=%s', (selector, attribute, value) => {
  const { container } = render(<div className="md-renderer">
    <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeKatex, rehypeDirAuto]}>
      {String.raw`Inline $\sqrt{x}$.`}
    </ReactMarkdown>
  </div>)
  const root = container.firstElementChild!
  const range = document.createRange()
  range.selectNodeContents(root)
  expect(encode(range).custom).not.toBeNull()
  root.querySelector(selector)!.setAttribute(attribute, value)
  expect(encode(range).custom).toBeNull()
})

afterEach(() => {
  document.getSelection()?.removeAllRanges()
  document.querySelectorAll('[data-clipboard-fixture]').forEach(root => root.remove())
})

it('distinguishes literal dollar text and code from KaTeX and keeps adjoining blocks separate', () => {
  const root = renderMath(`<p>Before <code>$literal$</code> $raw$ and ${inline('q^2')}</p>${display}<p>After</p>`)
  const range = document.createRange()
  range.selectNodeContents(root)
  const { plain, blocks } = encode(range)
  expect(plain).toBe('Before $literal$ $raw$ and $q^2$\n\n$$' + multiline + '$$\n\nAfter')
  expect(blocks).toEqual([
    { kind: 'paragraph', parts: [
      { kind: 'text', value: 'Before ' },
      { kind: 'code', value: '$literal$' },
      { kind: 'text', value: ' $raw$ and ' },
      { kind: 'inlineMath', value: 'q^2' },
    ] },
    { kind: 'displayMath', value: multiline },
    { kind: 'paragraph', parts: [{ kind: 'text', value: 'After' }] },
  ])
})

it('rejects cutting into paragraph text or a rendered formula', () => {
  const root = renderMath(`<p>Before ${inline('q')} after</p>`)
  const paragraph = root.firstElementChild!
  const range = document.createRange()
  range.setStart(paragraph.firstChild!, 1)
  range.setEnd(paragraph.lastChild!, paragraph.lastChild!.textContent!.length)
  expect(encode(range).custom).toBeNull()
  range.selectNodeContents(paragraph.querySelector('.katex-html')!)
  expect(encode(range).custom).toBeNull()
  range.setStart(paragraph.firstChild!, 0)
  range.setEnd(paragraph.lastChild!, paragraph.lastChild!.textContent!.length)
  expect(encode(range).blocks).toHaveLength(1)
})

it.each([
  ['list', '<ul><li><p>Container FORMULA</p></li></ul>'],
  ['quote', '<blockquote><p>Container FORMULA</p></blockquote>'],
  ['table', '<table><tr><td><p>Container FORMULA</p></td></tr></table>'],
  ['styled paragraph', '<p><strong>Container FORMULA</strong></p>'],
  ['explicit paragraph formatting', '<p style="text-align:right">Container FORMULA</p>'],
])('leaves %s selections and mixed ranges on the ordinary path', (_, fixture) => {
  const root = renderMath(`<p>Top ${inline('q')}</p>${fixture.replace('FORMULA', inline('r'))}`)
  const range = document.createRange()
  range.selectNodeContents(root.firstElementChild!)
  expect(encode(range).custom).not.toBeNull()
  range.selectNodeContents(root.lastElementChild!)
  expect(encode(range).custom).toBeNull()
  range.selectNodeContents(root)
  expect(encode(range).custom).toBeNull()
})

it('projects a rendered Markdown table and surrounding formulas into matching clipboard formats', () => {
  const { container } = render(<RichMarkdownRenderer enableMath content={String.raw`Intro $q$.

| Symbol | Value |
| --- | --- |
| Root | $\sqrt{x}$ |
| Empty | |

End $z$.`} />)
  const root = container.querySelector('.md-renderer')!
  const range = document.createRange()
  range.selectNodeContents(root)
  const { plain, custom, blocks } = encode(range)
  expect(plain).toBe('Intro $q$.\n\nSymbol\tValue\nRoot\t$\\sqrt{x}$\nEmpty\t\n\nEnd $z$.')
  expect(blocks?.map(block => block.kind)).toEqual(['paragraph', 'table', 'paragraph'])
  expect(decode(plain.replace('Symbol\tValue', 'Symbol Value'), custom)).toBeNull()
  const malformed = JSON.parse(custom!)
  malformed.blocks[1].rows[2].pop()
  expect(decode(plain, JSON.stringify(malformed))).toBeNull()

  range.setStart(root.querySelector('p')!.firstChild!, 2)
  const trailingText = root.querySelectorAll('p')[1].lastChild as Text
  range.setEnd(trailingText, trailingText.length - 1)
  expect(encode(range).plain).toBe(plain.slice(2, -1))
  range.selectNodeContents(root)

  const value = root.querySelector('tbody td:nth-child(2)')!
  value.setAttribute('colspan', '2')
  expect(encode(range).custom).toBeNull()
  value.removeAttribute('colspan')
  range.setStart(root.querySelector('tbody td')!.firstChild!, 1)
  expect(encode(range).custom).toBeNull()
  expect(textFromDomSelection(document.getSelection(), true)).toContain('oot\t$\\sqrt{x}$\nEmpty')
})

it('keeps the empty first and last cells in a partial table plain-text selection', () => {
  const { container } = render(<RichMarkdownRenderer enableMath content={`| A | B | C |
| --- | --- | --- |
| | $x^2$ | tail |
| | Last | |`} />)
  const range = document.createRange()
  range.selectNodeContents(container.querySelector('tbody')!)
  expect(encode(range).custom).toBeNull()
  expect(textFromDomSelection(document.getSelection(), true)).toBe('\t$x^2$\ttail\n\tLast\t')
})

it('keeps leading, trailing and consecutive empty rows in a partial single-column table', () => {
  const { container } = render(<RichMarkdownRenderer enableMath content={`**Before paragraph.**

| Values |
| --- |
| |
| $x^2$ |
| |
| |
| $y^2$ |
| |

After paragraph.`} />)
  const root = container.querySelector('.md-renderer')!
  const range = document.createRange()
  range.selectNodeContents(root.querySelector('tbody')!)
  expect(encode(range).custom).toBeNull()
  expect(textFromDomSelection(document.getSelection(), true)).toBe('\n$x^2$\n\n\n$y^2$\n')

  range.selectNodeContents(root)
  expect(encode(range).custom).toBeNull()
  expect(textFromDomSelection(document.getSelection(), true))
    .toBe('Before paragraph.\n\nValues\n\n$x^2$\n\n\n$y^2$\n\n\nAfter paragraph.')
})

it('keeps a selected multiline display formula whole', () => {
  const root = renderMath(display)
  const range = document.createRange()
  range.selectNode(root.querySelector('.katex-display')!)
  const encoded = encode(range)
  expect(encoded.blocks).toEqual([{ kind: 'displayMath', value: multiline }])
  expect(decode(encoded.plain.replace(/\n/g, '\r\n'), encoded.custom)).toEqual(encoded.blocks)
  expect(decode(encoded.plain.replace('\n', ' '), encoded.custom)).toBeNull()
})

it('keeps plain and cross-message selections on the ordinary clipboard path', () => {
  const first = renderMath(`<p>Plain text</p>${inline('q')}`)
  const second = renderMath(`<p>Another message ${inline('r')}</p>`)
  const range = document.createRange()
  range.selectNodeContents(first.querySelector('p')!)
  expect(encode(range)).toEqual({ plain: 'Plain text', custom: null, blocks: null })
  range.setEndAfter(second.lastChild!)
  expect(encode(range).custom).toBeNull()
})

it('retains selected code blocks as code and omits custom data for a truncated selection', () => {
  const root = renderMath(`<pre><code>$code$\nsecond line</code></pre><p>${inline('q')}</p>`)
  const range = document.createRange()
  range.selectNodeContents(root)
  expect(encode(range).blocks?.[0]).toEqual({ kind: 'codeBlock', value: '$code$\nsecond line', language: 'text' })
  root.append(document.createTextNode('x'.repeat(12_000)))
  range.selectNodeContents(root)
  expect(encode(range).custom).toBeNull()
})

it('rejects unsupported, oversize and unrelated data before building editor blocks', () => {
  const root = renderMath(`<p>${inline('q')}</p>`)
  const range = document.createRange()
  range.selectNodeContents(root)
  const { plain, custom } = encode(range)
  expect(custom).not.toBeNull()
  expect(decode(plain, custom, ['text/html'])).toBeNull()
  expect(decode(plain, custom, ['Files'])).toBeNull()
  expect(decode('$r$', custom)).toBeNull()
  expect(decode(plain, custom!.replace('"value":"q"', '"value":"different"'))).toBeNull()
  expect(decode(plain, custom!.replace('"version":3', '"version":1'))).toBeNull()
  expect(decode(plain, '{')).toBeNull()
  expect(decode(plain, custom!.padEnd(64_001))).toBeNull()
  const tooMany = '$q$'.repeat(65)
  expect(decode(tooMany, JSON.stringify({
    version: 3,
    blocks: [{ kind: 'paragraph', parts: Array.from({ length: 65 }, () => ({ kind: 'inlineMath', value: 'q' })) }],
  }))).toBeNull()
  const oversizedFormula = 'q'.repeat(2_049)
  const oversizedPlain = '$' + oversizedFormula + '$'
  expect(decode(oversizedPlain, JSON.stringify({
    version: 3,
    blocks: [{ kind: 'paragraph', parts: [{ kind: 'inlineMath', value: oversizedFormula }] }],
  }))).toBeNull()
})

it.each([
  ['Keep the gap ', 'Keepthegap '],
  ['Keep the gap ', 'Keep the g ap '],
  ['print("a b")', 'print("ab")'],
  ['print("ab")', 'print("a b")'],
  ['if True:\n    print("a  b")', 'if True:\n  print("a  b")'],
])('does not accept %j as %j', (visible, changed) => {
  const codeBlock = visible.includes('\n')
  const separator = codeBlock ? '\n\n' : ''
  const blocks = codeBlock
    ? [{ kind: 'codeBlock', value: changed }, { kind: 'paragraph', parts: [{ kind: 'inlineMath', value: 'q' }] }]
    : [{ kind: 'paragraph', parts: [
      { kind: visible.startsWith('print') ? 'code' : 'text', value: changed },
      { kind: 'inlineMath', value: 'q' },
    ] }]
  expect(decode(visible + separator + '$q$', JSON.stringify({ version: 3, blocks }))).toBeNull()
})

it.each([[false, false], [true, false], [true, true]])(
  'copies complete real Prism code and rejects partial code (line numbers=%s, wrap=%s)',
  (lineNumbers, wrap) => {
    prismSettings.lineNumbers = lineNumbers
    prismSettings.wrap = wrap
    const raw = 'if True:\n    print("a  b")\n\tprint("x y")'
    const { container } = render(<div className="md-renderer">
      <div data-chat-copy-code-shell><div data-chat-copy-code-shell>
        <RichCodeBlock raw={raw} lang="python" />
      </div></div>
      <p dangerouslySetInnerHTML={{ __html: inline('q') }} />
    </div>)
    const root = container.firstElementChild!
    const pre = root.querySelector('pre')!
    const code = pre.querySelector('[data-chat-prism-code]')!
    expect(pre.querySelectorAll('.react-syntax-highlighter-line-number')).toHaveLength(lineNumbers ? 3 : 0)
    const range = document.createRange()
    range.selectNodeContents(root)
    const full = encode(range)
    expect(full.plain).toBe(raw + '\n\n$q$')
    expect(full.blocks?.[0]).toEqual({ kind: 'codeBlock', value: raw, language: 'python' })
    expect(decode(full.plain.replace(/\n/g, '\r\n'), full.custom)).toEqual(full.blocks)

    code.setAttribute('title', 'Added meaning')
    expect(encode(range).custom).toBeNull()
    code.removeAttribute('title')

    const walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT)
    let text = walker.nextNode()
    while (text && !text.textContent?.includes('a  b')) text = walker.nextNode()
    range.setStart(text!, text!.textContent!.indexOf('a  b') + 1)
    const partial = encode(range)
    expect(partial.custom).toBeNull()
    const gutter = pre.querySelector('.react-syntax-highlighter-line-number')
    if (gutter) {
      range.setStart(gutter.firstChild!, 0)
      expect(encode(range).custom).toBeNull()
    }
  }
)

it('leaves selections with unhandled structural content on the ordinary path', () => {
  const root = renderMath(`<pre><code>line<br>other</code></pre>${inline('q')}`)
  const range = document.createRange()
  range.selectNodeContents(root)
  expect(encode(range).custom).toBeNull()
  const table = renderMath(`<table><tr><td>Before ${inline('q')}</td></tr></table>`)
  range.selectNodeContents(table.querySelector('td')!)
  expect(encode(range).custom).toBeNull()
})
