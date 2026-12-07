import { describe, expect, it } from 'vitest'
import { refractor } from 'refractor/core'
import cpp from 'refractor/cpp'
import python from 'refractor/python'
import typescript from 'refractor/typescript'
import * as reactSyntaxHighlighterCreateElement from 'react-syntax-highlighter/dist/esm/create-element'
import oneLight from 'react-syntax-highlighter/dist/esm/styles/prism/one-light'
import oneDark from 'react-syntax-highlighter/dist/esm/styles/prism/one-dark'
import dracula from 'react-syntax-highlighter/dist/esm/styles/prism/dracula'
import {
  collectTokenSpans,
  createStyleObject,
  themeBackground,
  themeForeground,
  type HastElement,
  type HastNode,
  type PrismStylesheet,
} from '@/features/notes/components/notePrismTokens'

// The published typings only describe the default export, so read the named one
// through the module namespace object (this is the function chat's renderer uses).
const rshCreateStyleObject = (
  reactSyntaxHighlighterCreateElement as unknown as {
    createStyleObject: (
      classNames: string[],
      elementStyle: Record<string, unknown>,
      stylesheet: unknown,
    ) => Record<string, unknown>
  }
).createStyleObject

refractor.register(cpp)
refractor.register(python)
refractor.register(typescript)

const THEMES: Array<[string, PrismStylesheet]> = [
  ['oneLight', oneLight as unknown as PrismStylesheet],
  ['oneDark', oneDark as unknown as PrismStylesheet],
  ['dracula', dracula as unknown as PrismStylesheet],
]

const SAMPLES: Array<[string, string]> = [
  [
    'cpp',
    [
      '#include <vector>',
      '// sum helper',
      'template <typename T>',
      'T sum(const std::vector<T>& v) {',
      '  T acc = 0; // start',
      '  for (const auto& x : v) acc += x;',
      '  return acc;',
      '}',
      'int main() { return sum(std::vector<int>{1, 2, 3}) > 0 ? 0 : 1; }',
      '',
    ].join('\n'),
  ],
  [
    'python',
    ['import os', '', '@decorator', 'def f(x: int = 3) -> str:', '    """doc"""', '    return f"{x!r}"', ''].join('\n'),
  ],
  [
    'typescript',
    ['export const add = (a: number, b: number): number => a + b', 'type T = { a?: string }', ''].join('\n'),
  ],
]

// Mirrors react-syntax-highlighter's `flattenCodeTree`: a leaf's class names are
// the de-duplicated concatenation of every ancestor token.
function flattenLeaves(
  nodes: readonly HastNode[],
  classNames: string[] = [],
  leaves: Array<{ text: string; className: string[] }> = [],
) {
  for (const node of nodes) {
    if (node.type === 'text') {
      leaves.push({ text: node.value, className: Array.from(new Set(classNames)) })
      continue
    }
    const own = Array.isArray(node.properties?.className)
      ? (node.properties?.className as string[])
      : []
    flattenLeaves((node as HastElement).children ?? [], classNames.concat(own), leaves)
  }
  return leaves
}

describe('createStyleObject', () => {
  it('matches react-syntax-highlighter for every token of real samples', () => {
    for (const [language, code] of SAMPLES) {
      const tree = refractor.highlight(code, language)
      for (const [themeName, theme] of THEMES) {
        for (const leaf of flattenLeaves(tree.children as HastNode[])) {
          expect(
            createStyleObject(leaf.className, theme),
            `${language}/${themeName} token "${leaf.text.slice(0, 24)}"`,
          ).toEqual(rshCreateStyleObject(leaf.className, {}, theme))
        }
      }
    }
  })

  it('resolves the same style regardless of whether "token" is leading or missing', () => {
    const theme = THEMES[0][1]
    expect(createStyleObject(['token', 'keyword'], theme)).toEqual(
      createStyleObject(['keyword'], theme),
    )
  })

  it('ignores class names the stylesheet does not define', () => {
    expect(createStyleObject(['token', 'not-a-real-token'], THEMES[0][1])).toEqual({})
  })
})

describe('collectTokenSpans', () => {
  it('returns contiguous spans covering exactly the source text', () => {
    for (const [language, code] of SAMPLES) {
      const tree = refractor.highlight(code, language)
      const spans = collectTokenSpans(tree.children as HastNode[], THEMES[0][1])
      let cursor = 0
      for (const span of spans) {
        expect(span.from).toBeGreaterThanOrEqual(cursor)
        expect(span.to).toBeGreaterThan(span.from)
        cursor = span.to
      }
      expect(cursor).toBeLessThanOrEqual(code.length)
      expect(spans.length).toBeGreaterThan(0)
    }
  })

  it('skips unstyled text instead of emitting empty decorations', () => {
    const tree = refractor.highlight('plain words only', 'text')
    const spans = collectTokenSpans(tree.children as HastNode[], THEMES[0][1])
    expect(spans).toEqual([])
  })

  it('drops spans that carry no style for the active theme', () => {
    const tree = refractor.highlight('const answer = 42;', 'typescript')
    const spans = collectTokenSpans(tree.children as HastNode[], {})
    expect(spans).toEqual([])
  })

  it('is stable across offsets so callers can map into document positions', () => {
    const code = 'const answer = 42;'
    const tree = refractor.highlight(code, 'typescript')
    const base = collectTokenSpans(tree.children as HastNode[], THEMES[0][1])
    const shifted = collectTokenSpans(tree.children as HastNode[], THEMES[0][1], 7)
    expect(shifted.map((span) => span.from - 7)).toEqual(base.map((span) => span.from))
    expect(shifted.map((span) => span.to - 7)).toEqual(base.map((span) => span.to))
    expect(shifted[0]?.style).toEqual(base[0]?.style)
  })
})

describe('theme colours', () => {
  it('reads the base colours chat applies to the block', () => {
    const light = THEMES[0][1]
    expect(themeBackground(light)).toBe('hsl(230, 1%, 98%)')
    expect(themeForeground(light)).toBe('hsl(230, 8%, 24%)')
  })

  it('returns undefined for an empty stylesheet', () => {
    expect(themeBackground({})).toBeUndefined()
    expect(themeForeground({})).toBeUndefined()
  })
})
