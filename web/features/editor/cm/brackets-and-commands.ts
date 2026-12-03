import { markdownKeymap } from '@codemirror/lang-markdown'
import { syntaxTree } from '@codemirror/language'
import { EditorSelection, type EditorState, type Extension } from '@codemirror/state'
import { EditorView, keymap } from '@codemirror/view'
import { getBlockIdAtPos } from './block-tracker'
import type {
  EditorBlockAction,
  EditorFormatType,
  EditorSelectionInfo,
} from '../model/types'

const WRAP_PAIRS: Record<string, [string, string]> = {
  '(': ['(', ')'],
  '[': ['[', ']'],
  '{': ['{', '}'],
  '"': ['"', '"'],
  "'": ["'", "'"],
  '`': ['`', '`'],
  '*': ['*', '*'],
  _: ['_', '_'],
  '~': ['~', '~'],
  $: ['$', '$'],
}

/**
 * Wraps non-empty selections with matching delimiters/brackets and balances
 * nested `[[|]]` when typing `[` inside `[|]`.
 */
export const bracketAndWrapExtension: Extension = EditorView.inputHandler.of(
  (view, from, to, text) => {
    if (view.state.readOnly || view.composing) return false

    const pair = WRAP_PAIRS[text]
    if (!pair) return false

    // Wrap non-empty selection in place
    if (from < to) {
      const selected = view.state.doc.sliceString(from, to)
      view.dispatch({
        changes: { from, to, insert: `${pair[0]}${selected}${pair[1]}` },
        selection: EditorSelection.range(from + pair[0].length, to + pair[0].length),
      })
      return true
    }

    // Balance `[[` when typing `[` right inside `[|]`
    if (text === '[') {
      const prevChar = from > 0 ? view.state.doc.sliceString(from - 1, from) : ''
      const nextChar =
        from < view.state.doc.length ? view.state.doc.sliceString(from, from + 1) : ''
      if (prevChar === '[' && nextChar === ']') {
        view.dispatch({
          changes: { from, to: from, insert: '[]' },
          selection: EditorSelection.cursor(from + 1),
        })
        return true
      }
    }

    return false
  }
)

const FORMAT_MARKERS: Record<
  Exclude<EditorFormatType, 'link' | 'clear'>,
  [string, string]
> = {
  strong: ['**', '**'],
  em: ['*', '*'],
  u: ['<u>', '</u>'],
  del: ['~~', '~~'],
  mark: ['<mark>', '</mark>'],
  inline_code: ['`', '`'],
  inline_math: ['$', '$'],
}

function stripInlineFormatting(text: string): string {
  return text
    .replaceAll(/<\/?(?:u|mark)>/gi, '')
    .replace(/\*\*([\s\S]*?)\*\*/g, '$1')
    .replace(/__([\s\S]*?)__/g, '$1')
    .replace(/~~([\s\S]*?)~~/g, '$1')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\*([^*\n]+)\*/g, '$1')
    .replace(/_([^_\n]+)_/g, '$1')
    .replace(/\$([^$\n]+)\$/g, '$1')
}

function toggleWrapperRange(
  view: EditorView,
  targetFrom: number,
  targetTo: number,
  prefix: string,
  suffix: string,
  preserveCaretPos: number | null
): void {
  const doc = view.state.doc

  // Check if already wrapped immediately outside target range
  if (
    targetFrom >= prefix.length &&
    targetTo + suffix.length <= doc.length &&
    doc.sliceString(targetFrom - prefix.length, targetFrom) === prefix &&
    doc.sliceString(targetTo, targetTo + suffix.length) === suffix
  ) {
    const nextSel =
      preserveCaretPos !== null
        ? EditorSelection.cursor(Math.max(0, preserveCaretPos - prefix.length))
        : EditorSelection.range(targetFrom - prefix.length, targetTo - prefix.length)
    view.dispatch({
      changes: [
        { from: targetFrom - prefix.length, to: targetFrom, insert: '' },
        { from: targetTo, to: targetTo + suffix.length, insert: '' },
      ],
      selection: nextSel,
    })
    view.focus()
    return
  }

  const targetText = doc.sliceString(targetFrom, targetTo)
  // Check if target range itself includes wrapper
  if (
    targetText.startsWith(prefix) &&
    targetText.endsWith(suffix) &&
    targetText.length >= prefix.length + suffix.length
  ) {
    const inner = targetText.slice(prefix.length, targetText.length - suffix.length)
    const nextSel =
      preserveCaretPos !== null
        ? EditorSelection.cursor(
            Math.max(
              targetFrom,
              Math.min(targetFrom + inner.length, preserveCaretPos - prefix.length)
            )
          )
        : EditorSelection.range(targetFrom, targetFrom + inner.length)
    view.dispatch({
      changes: { from: targetFrom, to: targetTo, insert: inner },
      selection: nextSel,
    })
    view.focus()
    return
  }

  const nextSel =
    preserveCaretPos !== null
      ? EditorSelection.cursor(preserveCaretPos + prefix.length)
      : EditorSelection.range(targetFrom + prefix.length, targetTo + prefix.length)
  view.dispatch({
    changes: { from: targetFrom, to: targetTo, insert: `${prefix}${targetText}${suffix}` },
    selection: nextSel,
  })
  view.focus()
}

export function toggleInlineFormat(view: EditorView, type: EditorFormatType): void {
  if (view.state.readOnly) return
  const sel = view.state.selection.main
  const { from, to, head } = sel
  const doc = view.state.doc

  if (type === 'clear') {
    let targetFrom = from
    let targetTo = to
    if (from === to) {
      const word = view.state.wordAt(head)
      if (word) {
        targetFrom = word.from
        targetTo = word.to
      } else {
        const line = doc.lineAt(head)
        targetFrom = line.from
        targetTo = line.to
      }
    }
    const raw = doc.sliceString(targetFrom, targetTo)
    const cleaned = stripInlineFormatting(raw)
    if (cleaned === raw) return
    view.dispatch({
      changes: { from: targetFrom, to: targetTo, insert: cleaned },
      selection:
        from === to
          ? EditorSelection.cursor(Math.min(targetFrom + cleaned.length, head))
          : EditorSelection.range(targetFrom, targetFrom + cleaned.length),
    })
    view.focus()
    return
  }

  if (type === 'link') {
    applyLink(view, 'https://')
    return
  }

  const [prefix, suffix] = FORMAT_MARKERS[type]

  if (from < to) {
    toggleWrapperRange(view, from, to, prefix, suffix, null)
    return
  }

  // Collapsed cursor directly between empty paired markers `**|**`
  if (
    head >= prefix.length &&
    head + suffix.length <= doc.length &&
    doc.sliceString(head - prefix.length, head) === prefix &&
    doc.sliceString(head, head + suffix.length) === suffix
  ) {
    view.dispatch({
      changes: { from: head - prefix.length, to: head + suffix.length, insert: '' },
      selection: EditorSelection.cursor(head - prefix.length),
    })
    view.focus()
    return
  }

  // Word under cursor
  const word = view.state.wordAt(head)
  if (word && word.from < word.to) {
    toggleWrapperRange(view, word.from, word.to, prefix, suffix, head)
    return
  }

  // Empty spot: insert marker pair and place caret inside
  view.dispatch({
    changes: { from: head, to: head, insert: `${prefix}${suffix}` },
    selection: EditorSelection.cursor(head + prefix.length),
  })
  view.focus()
}

export function applyLink(
  view: EditorView,
  href: string,
  customLabel?: string
): void {
  if (view.state.readOnly) return
  const sel = view.state.selection.main
  if (sel.from < sel.to) {
    const selected = view.state.doc.sliceString(sel.from, sel.to)
    const label = customLabel !== undefined ? customLabel || href : selected || href
    const insert = `[${label}](${href})`
    view.dispatch({
      changes: { from: sel.from, to: sel.to, insert },
      selection: EditorSelection.cursor(sel.from + insert.length),
    })
    view.focus()
    return
  }

  const existingLink = getLinkAtPos(view.state, sel.head)
  if (existingLink) {
    const label = customLabel !== undefined ? customLabel || href : existingLink.label || href
    const insert = `[${label}](${href})`
    view.dispatch({
      changes: { from: existingLink.from, to: existingLink.to, insert },
      selection: EditorSelection.cursor(existingLink.from + insert.length),
    })
    view.focus()
    return
  }

  const word = view.state.wordAt(sel.head)
  if (word && word.from < word.to) {
    const wordText = view.state.doc.sliceString(word.from, word.to)
    const label = customLabel !== undefined ? customLabel || href : wordText
    const insert = `[${label}](${href})`
    view.dispatch({
      changes: { from: word.from, to: word.to, insert },
      selection: EditorSelection.cursor(word.from + insert.length),
    })
    view.focus()
    return
  }

  const label = customLabel !== undefined ? customLabel : href === 'https://' ? '' : href
  const insert = `[${label}](${href})`
  const caretOffset = label ? insert.length : 1
  view.dispatch({
    changes: { from: sel.head, to: sel.head, insert },
    selection: EditorSelection.cursor(sel.head + caretOffset),
  })
  view.focus()
}

const LINE_ACTION_PREFIX_MATCHERS: Partial<Record<EditorBlockAction, RegExp>> = {
  'heading-1': /^#\s/,
  'heading-2': /^##\s/,
  'heading-3': /^###\s/,
  'heading-4': /^####\s/,
  'heading-5': /^#####\s/,
  'heading-6': /^######\s/,
  'bullet-list': /^\s*[-*+]\s+(?!\[[ xX]\])/,
  'order-list': /^\s*\d+[.)]\s+/,
  'task-list': /^\s*[-*+]\s+\[[ xX]\]\s+/,
  'block-quote': /^\s*>\s?/,
}

const STRIP_LINE_PREFIX_RE =
  /^\s*(?:#{1,6}\s+|[-*+]\s+\[[ xX]\]\s+|[-*+]\s+|\d+[.)]\s+|>\s?)/

export function actionToMarkdownSnippet(action: EditorBlockAction): string {
  switch (action) {
    case 'heading-1':
      return '# '
    case 'heading-2':
      return '## '
    case 'heading-3':
      return '### '
    case 'heading-4':
      return '#### '
    case 'heading-5':
      return '##### '
    case 'heading-6':
      return '###### '
    case 'bullet-list':
      return '- '
    case 'order-list':
      return '1. '
    case 'task-list':
      return '- [ ] '
    case 'block-quote':
      return '> '
    case 'callout':
      return '> [!note] Note\n> '
    case 'code-block':
      return '```\n\n```'
    case 'math-block':
      return '$$\n\n$$'
    case 'mermaid':
      return '```mermaid\nflowchart TD\n  A[Start] --> B[End]\n```'
    case 'table':
      return '| Column 1 | Column 2 |\n| --- | --- |\n|  |  |'
    case 'thematic-break':
      return '---'
    case 'paragraph':
    default:
      return ''
  }
}

export function transformActiveBlock(view: EditorView, action: EditorBlockAction): void {
  if (view.state.readOnly) return
  const doc = view.state.doc
  const sel = view.state.selection.main
  const startLineNo = doc.lineAt(sel.from).number
  const endPos = sel.to > sel.from && doc.lineAt(sel.to).from === sel.to ? sel.to - 1 : sel.to
  const endLineNo = Math.max(startLineNo, doc.lineAt(endPos).number)

  if (action === 'footnote') {
    const fullText = doc.toString()
    let maxNum = 0
    for (const match of fullText.matchAll(/\[\^(\d+)\]/g)) {
      const n = Number(match[1])
      if (Number.isFinite(n) && n > maxNum) maxNum = n
    }
    const nextNum = maxNum + 1
    const refMarker = `[^${nextNum}]`
    const defText = `\n\n[^${nextNum}]: `
    const insertAtEnd = doc.length
    view.dispatch({
      changes: [
        { from: sel.head, to: sel.head, insert: refMarker },
        { from: insertAtEnd, to: insertAtEnd, insert: defText },
      ],
      selection: EditorSelection.cursor(insertAtEnd + refMarker.length + defText.length),
    })
    view.focus()
    return
  }

  if (action === 'callout') {
    const firstLine = doc.line(startLineNo)
    const lastLine = doc.line(endLineNo)
    const bodyLines: string[] = []
    for (let ln = startLineNo; ln <= endLineNo; ln += 1) {
      const cleaned = doc
        .line(ln)
        .text.replace(/^[/、]\S*$/, '')
        .replace(/^\s*>\s?/, '')
      if (cleaned) bodyLines.push(`> ${cleaned}`)
    }
    const snippet =
      bodyLines.length > 0
        ? `> [!note] Note\n${bodyLines.join('\n')}`
        : '> [!note] Note\n> '
    view.dispatch({
      changes: { from: firstLine.from, to: lastLine.to, insert: snippet },
      selection: EditorSelection.cursor(firstLine.from + snippet.length),
    })
    view.focus()
    return
  }

  const prefixMatcher = LINE_ACTION_PREFIX_MATCHERS[action]
  if (prefixMatcher || action === 'paragraph') {
    const targetLines = Array.from(
      { length: endLineNo - startLineNo + 1 },
      (_, idx) => doc.line(startLineNo + idx)
    )
    const shouldToggleOff =
      action !== 'paragraph' &&
      Boolean(prefixMatcher) &&
      targetLines.every(l => prefixMatcher!.test(l.text))

    const nextLines = targetLines.map((l, idx) => {
      const strippedSlash =
        targetLines.length === 1 ? l.text.replace(/^[/、]\S*$/, '') : l.text
      const clean = strippedSlash.replace(STRIP_LINE_PREFIX_RE, '').trimEnd()
      if (shouldToggleOff || action === 'paragraph') {
        return clean
      }
      const prefix =
        action === 'order-list' ? `${idx + 1}. ` : actionToMarkdownSnippet(action)
      return `${prefix}${clean}`
    })

    const firstFrom = targetLines[0].from
    const lastTo = targetLines[targetLines.length - 1].to
    const replacement = nextLines.join('\n')
    view.dispatch({
      changes: { from: firstFrom, to: lastTo, insert: replacement },
      selection:
        targetLines.length > 1
          ? EditorSelection.range(firstFrom, firstFrom + replacement.length)
          : EditorSelection.cursor(firstFrom + replacement.length),
    })
    view.focus()
    return
  }

  const line = doc.lineAt(sel.head)
  const replacement = actionToMarkdownSnippet(action)
  const cursorOffset =
    action === 'code-block'
      ? 4
      : action === 'math-block'
        ? 3
        : replacement.length
  view.dispatch({
    changes: { from: line.from, to: line.to, insert: replacement },
    selection: EditorSelection.cursor(line.from + cursorOffset),
  })
  view.focus()
}

export function toggleTaskCheckboxOnActiveLines(view: EditorView): void {
  if (view.state.readOnly) return
  const doc = view.state.doc
  const sel = view.state.selection.main
  const startLineNo = doc.lineAt(sel.from).number
  const endPos = sel.to > sel.from && doc.lineAt(sel.to).from === sel.to ? sel.to - 1 : sel.to
  const endLineNo = Math.max(startLineNo, doc.lineAt(endPos).number)

  const lines = Array.from(
    { length: endLineNo - startLineNo + 1 },
    (_, idx) => doc.line(startLineNo + idx)
  )
  const nextLines = lines.map(l => {
    const uncheckedMatch = /^(\s*[-*+]\s+)\[ \](\s+.*)$/.exec(l.text)
    if (uncheckedMatch) return `${uncheckedMatch[1]}[x]${uncheckedMatch[2]}`
    const checkedMatch = /^(\s*[-*+]\s+)\[[xX]\](\s+.*)$/.exec(l.text)
    if (checkedMatch) return `${checkedMatch[1]}[ ]${checkedMatch[2]}`
    const clean = l.text.replace(STRIP_LINE_PREFIX_RE, '').trimEnd()
    return `- [ ] ${clean}`
  })

  const firstFrom = lines[0].from
  const lastTo = lines[lines.length - 1].to
  const replacement = nextLines.join('\n')
  view.dispatch({
    changes: { from: firstFrom, to: lastTo, insert: replacement },
    selection: EditorSelection.cursor(firstFrom + replacement.length),
  })
  view.focus()
}

export interface HeadingSectionInfo {
  level: number
  title: string
  lineFrom: number
  lineTo: number
  titleFrom: number
  titleTo: number
  sectionFrom: number
  sectionTo: number
}

export function getHeadingSectionRange(
  state: EditorState,
  pos: number
): HeadingSectionInfo | null {
  const doc = state.doc
  const line = doc.lineAt(Math.max(0, Math.min(pos, doc.length)))
  const match = /^(#{1,6})\s+(.*)$/.exec(line.text)
  if (!match) return null
  const level = match[1].length
  const title = match[2].trim()
  const titleOffset = match[1].length + 1
  const titleFrom = Math.min(line.to, line.from + titleOffset)
  const titleTo = line.to

  let sectionEndLineNo = doc.lines
  for (let ln = line.number + 1; ln <= doc.lines; ln += 1) {
    const candidate = doc.line(ln).text
    const headingMatch = /^(#{1,6})\s+/.exec(candidate)
    if (headingMatch && headingMatch[1].length <= level) {
      sectionEndLineNo = ln - 1
      break
    }
  }
  const sectionTo = doc.line(Math.max(line.number, sectionEndLineNo)).to

  return {
    level,
    title,
    lineFrom: line.from,
    lineTo: line.to,
    titleFrom,
    titleTo,
    sectionFrom: line.from,
    sectionTo,
  }
}

export interface LinkRangeInfo {
  label: string
  href: string
  from: number
  to: number
}

export function getLinkAtPos(state: EditorState, pos: number): LinkRangeInfo | null {
  const safePos = Math.max(0, Math.min(pos, state.doc.length))
  const tree = syntaxTree(state)
  let found: LinkRangeInfo | null = null
  tree.iterate({
    from: safePos,
    to: safePos,
    enter(node) {
      if (node.name === 'Link') {
        const urlNode = node.node.getChild('URL')
        const href = urlNode ? state.doc.sliceString(urlNode.from, urlNode.to) : ''
        const raw = state.doc.sliceString(node.from, node.to)
        const labelMatch = /^\[([^\]]*)\]/.exec(raw)
        found = {
          label: labelMatch ? labelMatch[1] : raw,
          href,
          from: node.from,
          to: node.to,
        }
        return false
      }
    },
  })
  return found
}

export function getActiveBlockKind(state: EditorState, pos: number): EditorBlockAction {
  const doc = state.doc
  const line = doc.lineAt(Math.max(0, Math.min(pos, doc.length)))
  const text = line.text
  const hMatch = /^(#{1,6})\s/.exec(text)
  if (hMatch) {
    return `heading-${hMatch[1].length}` as EditorBlockAction
  }
  if (/^\s*>\s*\[![A-Za-z0-9_-]+\]/.test(text)) return 'callout'
  if (/^\s*>\s?/.test(text)) return 'block-quote'
  if (/^\s*[-*+]\s+\[[ xX]\]\s/.test(text)) return 'task-list'
  if (/^\s*[-*+]\s/.test(text)) return 'bullet-list'
  if (/^\s*\d+[.)]\s/.test(text)) return 'order-list'
  return 'paragraph'
}

export function getActiveInlineFormats(
  state: EditorState,
  from: number,
  to: number
): string[] {
  const formats = new Set<string>()
  const tree = syntaxTree(state)
  tree.iterate({
    from,
    to,
    enter(node) {
      if (node.name === 'StrongEmphasis') formats.add('strong')
      else if (node.name === 'Emphasis') formats.add('em')
      else if (node.name === 'Strikethrough') formats.add('del')
      else if (node.name === 'InlineCode') formats.add('inline_code')
      else if (node.name === 'Link') formats.add('link')
    },
  })

  const rawSlice = state.doc.sliceString(
    Math.max(0, from - 6),
    Math.min(state.doc.length, to + 7)
  )
  if (/<u>[\s\S]*<\/u>/i.test(rawSlice)) formats.add('u')
  if (/<mark>[\s\S]*<\/mark>/i.test(rawSlice)) formats.add('mark')
  if (/\$[^$\n]+\$/.test(rawSlice)) formats.add('inline_math')
  return [...formats]
}

export function completePageLinkInView(
  view: EditorView,
  title: string,
  href: string
): void {
  if (view.state.readOnly) return
  const head = view.state.selection.main.head
  const line = view.state.doc.lineAt(head)
  const relOffset = head - line.from
  const before = line.text.slice(0, relOffset)
  const rawAfter = line.text.slice(relOffset)
  const trailingBracketMatch = /^(?:\]\s*\]|\])/.exec(rawAfter)
  const extraDelete = trailingBracketMatch ? trailingBracketMatch[0].length : 0

  const match = /\[\[([^\[\]\n]*)$/.exec(before)
  const insertion = `[${title}](${href}) `
  if (!match) {
    view.dispatch({
      changes: { from: head, to: head + extraDelete, insert: insertion },
      selection: EditorSelection.cursor(head + insertion.length),
    })
  } else {
    const triggerFrom = head - match[0].length
    view.dispatch({
      changes: { from: triggerFrom, to: head + extraDelete, insert: insertion },
      selection: EditorSelection.cursor(triggerFrom + insertion.length),
    })
  }
  view.focus()
}

export function consumeAtTriggerInView(view: EditorView, replacement = ''): void {
  if (view.state.readOnly) return
  const head = view.state.selection.main.head
  const line = view.state.doc.lineAt(head)
  const before = line.text.slice(0, head - line.from)
  const match = /(?:^|\s)(@[^\s\n]*)$/.exec(before)

  if (match) {
    const atFrom = head - match[1].length
    view.dispatch({
      changes: { from: atFrom, to: head, insert: replacement },
      selection: EditorSelection.cursor(atFrom + replacement.length),
    })
  } else if (replacement) {
    view.dispatch({
      changes: { from: head, to: head, insert: replacement },
      selection: EditorSelection.cursor(head + replacement.length),
    })
  }
  view.focus()
}

export function insertInlineTextInView(view: EditorView, snippet: string): void {
  if (view.state.readOnly) return
  const sel = view.state.selection.main
  const line = view.state.doc.lineAt(sel.head)
  if (/^[/、]\S*$/.test(line.text)) {
    view.dispatch({
      changes: { from: line.from, to: line.to, insert: snippet },
      selection: EditorSelection.cursor(line.from + snippet.length),
    })
  } else {
    view.dispatch({
      changes: { from: sel.from, to: sel.to, insert: snippet },
      selection: EditorSelection.cursor(sel.from + snippet.length),
    })
  }
  view.focus()
}

export function insertImageMarkdownInView(
  view: EditorView,
  alt: string,
  url: string
): void {
  if (view.state.readOnly) return
  const snippet = `![${alt}](${url})`
  const head = view.state.selection.main.head
  const line = view.state.doc.lineAt(head)
  const cleanCur = line.text.replace(/^[/、]\S*$/, '').trim()
  if (!cleanCur) {
    view.dispatch({
      changes: { from: line.from, to: line.to, insert: snippet },
      selection: EditorSelection.cursor(line.from + snippet.length),
    })
  } else {
    const insert = `\n\n${snippet}`
    view.dispatch({
      changes: { from: line.to, to: line.to, insert },
      selection: EditorSelection.cursor(line.to + insert.length),
    })
  }
  view.focus()
}

export function getCaretRect(view: EditorView, pos?: number): DOMRect {
  const targetPos = pos ?? view.state.selection.main.head
  try {
    const coords = view.coordsAtPos(targetPos)
    if (coords) {
      return new DOMRect(
        coords.left,
        coords.top,
        Math.max(1, coords.right - coords.left),
        Math.max(18, coords.bottom - coords.top)
      )
    }
  } catch {
    /* ignore coordsAtPos errors in jsdom */
  }
  return view.dom.getBoundingClientRect()
}

export function getSelectionInfoFromView(view: EditorView): EditorSelectionInfo | null {
  const sel = view.state.selection.main
  if (sel.empty || view.state.readOnly) return null

  const text = view.state.doc.sliceString(sel.from, sel.to).trim()
  if (!text) return null

  let rect: DOMRect
  try {
    const startCoords = view.coordsAtPos(sel.from)
    const endCoords = view.coordsAtPos(sel.to)
    if (startCoords && endCoords) {
      const left = Math.min(startCoords.left, endCoords.left)
      const right = Math.max(startCoords.right, endCoords.right)
      const top = Math.min(startCoords.top, endCoords.top)
      const bottom = Math.max(startCoords.bottom, endCoords.bottom)
      rect = new DOMRect(left, top, Math.max(1, right - left), Math.max(18, bottom - top))
    } else {
      rect = getCaretRect(view, sel.from)
    }
  } catch {
    rect = view.dom.getBoundingClientRect()
  }

  const formats = getActiveInlineFormats(view.state, sel.from, sel.to)
  const linkInfo = getLinkAtPos(view.state, sel.from)
  const isLink = Boolean(linkInfo) || formats.includes('link')
  const linkHref = linkInfo?.href ?? ''

  return {
    blockId: getBlockIdAtPos(view.state, sel.from),
    text,
    from: sel.from,
    to: sel.to,
    rect,
    formats,
    isLink,
    linkHref,
  }
}

export function createMarkdownKeymap(): Extension {
  const headingBindings = ([1, 2, 3, 4, 5, 6] as const).map(level => ({
    key: `Mod-${level}`,
    run: (view: EditorView) => {
      if (view.state.readOnly) return false
      transformActiveBlock(view, `heading-${level}` as EditorBlockAction)
      return true
    },
  }))

  return keymap.of([
    ...markdownKeymap,
    {
      key: 'Mod-b',
      run: view => {
        if (view.state.readOnly) return false
        toggleInlineFormat(view, 'strong')
        return true
      },
    },
    {
      key: 'Mod-i',
      run: view => {
        if (view.state.readOnly) return false
        toggleInlineFormat(view, 'em')
        return true
      },
    },
    {
      key: 'Mod-u',
      run: view => {
        if (view.state.readOnly) return false
        toggleInlineFormat(view, 'u')
        return true
      },
    },
    {
      key: 'Mod-`',
      run: view => {
        if (view.state.readOnly) return false
        toggleInlineFormat(view, 'inline_code')
        return true
      },
    },
    {
      key: 'Mod-Shift-s',
      run: view => {
        if (view.state.readOnly) return false
        toggleInlineFormat(view, 'del')
        return true
      },
    },
    {
      key: 'Mod-Shift-h',
      run: view => {
        if (view.state.readOnly) return false
        toggleInlineFormat(view, 'mark')
        return true
      },
    },
    {
      key: 'Mod-k',
      run: view => {
        if (view.state.readOnly) return false
        toggleInlineFormat(view, 'link')
        return true
      },
    },
    {
      key: 'Mod-l',
      run: view => {
        if (view.state.readOnly) return false
        toggleTaskCheckboxOnActiveLines(view)
        return true
      },
    },
    {
      key: 'Mod-0',
      run: view => {
        if (view.state.readOnly) return false
        transformActiveBlock(view, 'paragraph')
        return true
      },
    },
    ...headingBindings,
  ])
}
