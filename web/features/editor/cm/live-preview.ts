import { foldService, syntaxTree } from '@codemirror/language'
import {
  RangeSetBuilder,
  StateEffect,
  StateField,
  type EditorState,
} from '@codemirror/state'
import {
  Decoration,
  EditorView,
  ViewPlugin,
  type DecorationSet,
  type ViewUpdate,
} from '@codemirror/view'
import { getSpanForBlockId, getBlockIdAtPos } from './block-tracker'
import { getHeadingSectionRange } from './brackets-and-commands'
import { isDeepTutorFenceLine } from './deeptutor-blocks'
import {
  BulletMarkerWidget,
  CalloutWidget,
  HrWidget,
  ImageWidget,
  MathWidget,
  MermaidWidget,
  TableWidget,
  TaskCheckboxWidget,
} from './widgets'

export const markdownFoldService = foldService.of((state, lineStart, lineEnd) => {
  const heading = getHeadingSectionRange(state, lineStart)
  if (heading && heading.sectionTo > lineEnd) {
    return { from: lineEnd, to: heading.sectionTo }
  }

  let fenceFold: { from: number; to: number } | null = null
  const tree = syntaxTree(state)
  tree.iterate({
    from: lineStart,
    to: lineEnd,
    enter(node) {
      if (node.name === 'FencedCode' && node.from >= lineStart && node.to > lineEnd) {
        fenceFold = { from: lineEnd, to: node.to }
        return false
      }
    },
  })
  return fenceFold
})

export const setMouseSelectingEffect = StateEffect.define<boolean>()

export const mouseSelectingField = StateField.define<boolean>({
  create() {
    return false
  },
  update(value, tr) {
    for (const effect of tr.effects) {
      if (effect.is(setMouseSelectingEffect)) {
        return effect.value
      }
    }
    return value
  },
})

export const mouseSelectionTracker = ViewPlugin.fromClass(
  class {
    private active = false

    private readonly handleMouseDown = (event: MouseEvent) => {
      if (event.button !== 0) return
      const target = event.target as HTMLElement | null
      if (!target || !this.view.contentDOM.contains(target)) return
      if (!this.active) {
        this.active = true
        this.view.dispatch({ effects: setMouseSelectingEffect.of(true) })
      }
      window.addEventListener('mouseup', this.handleMouseEnd, { once: true })
      window.addEventListener('pointerup', this.handleMouseEnd, { once: true })
      window.addEventListener('blur', this.handleMouseEnd, { once: true })
    }

    private readonly handleMouseEnd = () => {
      window.removeEventListener('mouseup', this.handleMouseEnd)
      window.removeEventListener('pointerup', this.handleMouseEnd)
      window.removeEventListener('blur', this.handleMouseEnd)
      if (!this.active) return
      this.active = false
      // Defer release by a microtask/frame only if needed; synchronous dispatch updates CM6 immediately on mouseup
      if (this.view.dom.isConnected) {
        this.view.dispatch({ effects: setMouseSelectingEffect.of(false) })
      }
    }

    constructor(readonly view: EditorView) {
      this.view.dom.addEventListener('mousedown', this.handleMouseDown)
    }

    destroy() {
      this.view.dom.removeEventListener('mousedown', this.handleMouseDown)
      window.removeEventListener('mouseup', this.handleMouseEnd)
      window.removeEventListener('pointerup', this.handleMouseEnd)
      window.removeEventListener('blur', this.handleMouseEnd)
    }
  }
)

function selectionTouches(state: EditorState, from: number, to: number): boolean {
  for (const range of state.selection.ranges) {
    if (range.from <= to && range.to >= from) {
      return true
    }
  }
  return false
}

function parseTableLineCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  const cells: string[] = []
  let current = ''
  for (let i = 0; i < trimmed.length; i += 1) {
    if (trimmed[i] === '\\' && trimmed[i + 1] === '|') {
      current += '|'
      i += 1
    } else if (trimmed[i] === '|') {
      cells.push(current.trim())
      current = ''
    } else {
      current += trimmed[i]
    }
  }
  cells.push(current.trim())
  return cells
}

function isTableSeparatorLine(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed.includes('-')) return false
  const stripped = trimmed.replace(/^\|/, '').replace(/\|$/, '')
  const parts = stripped.split('|').map(p => p.trim())
  return parts.length > 0 && parts.every(p => /^:?-{3,}:?$/.test(p))
}

function buildBlockLivePreviewDecorations(state: EditorState): DecorationSet {
  const builder = new RangeSetBuilder<Decoration>()
  const doc = state.doc
  const totalLines = doc.lines
  let lineNo = 1

  while (lineNo <= totalLines) {
    const line = doc.line(lineNo)
    const text = line.text

    // Skip deeptutor-block fences (handled by deepTutorBlocksField)
    if (isDeepTutorFenceLine(text)) {
      const fenceMatch = /^\s*(`{3,}|~{3,})/.exec(text)
      const fenceChar = fenceMatch ? fenceMatch[1][0] : '`'
      const fenceLen = fenceMatch ? fenceMatch[1].length : 3
      const closeRe = new RegExp(`^\\s*${fenceChar}{${fenceLen},}\\s*$`)
      lineNo += 1
      while (lineNo <= totalLines && !closeRe.test(doc.line(lineNo).text)) {
        lineNo += 1
      }
      lineNo += 1
      continue
    }

    // Single-line $$formula$$
    const singleMath = /^\s*\$\$(.+?)\$\$\s*$/.exec(text)
    if (singleMath) {
      if (!selectionTouches(state, line.from, line.to)) {
        builder.add(
          line.from,
          line.to,
          Decoration.replace({
            widget: new MathWidget(singleMath[1], true, line.from + 2),
            block: true,
          })
        )
      }
      lineNo += 1
      continue
    }

    // Multi-line $$ ... $$
    if (/^\s*\$\$\s*$/.test(text)) {
      let endLineNo = lineNo + 1
      while (endLineNo <= totalLines && !/^\s*\$\$\s*$/.test(doc.line(endLineNo).text)) {
        endLineNo += 1
      }
      if (endLineNo <= totalLines) {
        const endLine = doc.line(endLineNo)
        if (!selectionTouches(state, line.from, endLine.to)) {
          const formula =
            endLineNo > lineNo + 1
              ? doc.sliceString(doc.line(lineNo + 1).from, doc.line(endLineNo - 1).to)
              : ''
          builder.add(
            line.from,
            endLine.to,
            Decoration.replace({
              widget: new MathWidget(formula, true, Math.min(line.to + 1, endLine.from)),
              block: true,
            })
          )
        }
        lineNo = endLineNo + 1
        continue
      }
    }

    // Mermaid fenced block
    const mermaidMatch = /^\s*(`{3,}|~{3,})\s*mermaid\s*$/i.exec(text)
    if (mermaidMatch) {
      const fenceChar = mermaidMatch[1][0]
      const fenceLen = mermaidMatch[1].length
      const closeRe = new RegExp(`^\\s*${fenceChar}{${fenceLen},}\\s*$`)
      let endLineNo = lineNo + 1
      while (endLineNo <= totalLines && !closeRe.test(doc.line(endLineNo).text)) {
        endLineNo += 1
      }
      if (endLineNo <= totalLines) {
        const endLine = doc.line(endLineNo)
        if (!selectionTouches(state, line.from, endLine.to)) {
          const code =
            endLineNo > lineNo + 1
              ? doc.sliceString(doc.line(lineNo + 1).from, doc.line(endLineNo - 1).to)
              : ''
          builder.add(
            line.from,
            endLine.to,
            Decoration.replace({
              widget: new MermaidWidget(code, Math.min(line.to + 1, endLine.from)),
              block: true,
            })
          )
        }
        lineNo = endLineNo + 1
        continue
      }
    }

    // Obsidian Callout block (> [!type] Optional Title)
    const calloutMatch = /^\s*>\s*\[!([A-Za-z0-9_-]+)\]([+-])?(?:\s+(.*))?$/.exec(text)
    if (calloutMatch) {
      let endLineNo = lineNo
      const bodyLines: string[] = []
      while (endLineNo + 1 <= totalLines && /^\s*>/.test(doc.line(endLineNo + 1).text)) {
        endLineNo += 1
        bodyLines.push(doc.line(endLineNo).text.replace(/^\s*>\s?/, ''))
      }
      const endLine = doc.line(endLineNo)
      if (!selectionTouches(state, line.from, endLine.to)) {
        builder.add(
          line.from,
          endLine.to,
          Decoration.replace({
            widget: new CalloutWidget(
              calloutMatch[1],
              calloutMatch[3] || '',
              bodyLines,
              line.from
            ),
            block: true,
          })
        )
      }
      lineNo = endLineNo + 1
      continue
    }

    // Standard code block (skip inner lines from table/hr/image parsing)
    const codeFence = /^\s*(`{3,}|~{3,})(.*)$/.exec(text)
    if (codeFence) {
      const fenceChar = codeFence[1][0]
      const fenceLen = codeFence[1].length
      const closeRe = new RegExp(`^\\s*${fenceChar}{${fenceLen},}\\s*$`)
      lineNo += 1
      while (lineNo <= totalLines && !closeRe.test(doc.line(lineNo).text)) {
        lineNo += 1
      }
      lineNo += 1
      continue
    }

    // GFM Table
    if (
      text.includes('|') &&
      lineNo + 1 <= totalLines &&
      isTableSeparatorLine(doc.line(lineNo + 1).text)
    ) {
      const rows: string[][] = [parseTableLineCells(text)]
      let endLineNo = lineNo + 1
      let scan = lineNo + 2
      while (scan <= totalLines) {
        const rowLine = doc.line(scan)
        if (!rowLine.text.trim() || !rowLine.text.includes('|')) break
        rows.push(parseTableLineCells(rowLine.text))
        endLineNo = scan
        scan += 1
      }
      const endLine = doc.line(endLineNo)
      if (!selectionTouches(state, line.from, endLine.to)) {
        builder.add(
          line.from,
          endLine.to,
          Decoration.replace({
            widget: new TableWidget(rows, line.from),
            block: true,
          })
        )
      }
      lineNo = endLineNo + 1
      continue
    }

    // Thematic break
    if (/^\s{0,3}(?:([-*_])\s*){3,}$/.test(text)) {
      if (!selectionTouches(state, line.from, line.to)) {
        builder.add(
          line.from,
          line.to,
          Decoration.replace({
            widget: new HrWidget(),
            block: true,
          })
        )
      }
      lineNo += 1
      continue
    }

    // Standalone image line
    const imageMatch = /^\s*!\[([^\]]*)\]\(([^)\s]+)\)\s*$/.exec(text)
    if (imageMatch) {
      if (!selectionTouches(state, line.from, line.to)) {
        builder.add(
          line.from,
          line.to,
          Decoration.replace({
            widget: new ImageWidget(imageMatch[1] || '', imageMatch[2], line.from),
            block: true,
          })
        )
      }
      lineNo += 1
      continue
    }

    lineNo += 1
  }

  return builder.finish()
}

export const livePreviewBlockField = StateField.define<DecorationSet>({
  create(state) {
    return buildBlockLivePreviewDecorations(state)
  },
  update(value, tr) {
    const mouseSelecting = tr.state.field(mouseSelectingField, false)
    const mouseSelectingChanged = tr.effects.some(effect =>
      effect.is(setMouseSelectingEffect)
    )
    if (mouseSelecting && !tr.docChanged) {
      return value
    }
    if (tr.docChanged || tr.selection || mouseSelectingChanged) {
      return buildBlockLivePreviewDecorations(tr.state)
    }
    return value
  },
  provide: field => EditorView.decorations.from(field),
})

interface InlineDecoItem {
  from: number
  to: number
  deco: Decoration
  isReplace?: boolean
}

function buildInlineLivePreviewDecorations(view: EditorView): DecorationSet {
  const state = view.state
  const doc = state.doc
  const items: InlineDecoItem[] = []

  const activeBlockId = getBlockIdAtPos(state, state.selection.main.head)
  const activeSpan = activeBlockId ? getSpanForBlockId(state, activeBlockId) : null

  const tree = syntaxTree(state)

  for (const { from: visFrom, to: visTo } of view.visibleRanges) {
    // Line-level decorations within visible ranges
    let pos = visFrom
    while (pos <= visTo) {
      const line = doc.lineAt(pos)
      if (activeSpan && line.number >= activeSpan.fromLine && line.number <= activeSpan.toLine) {
        items.push({
          from: line.from,
          to: line.from,
          deco: Decoration.line({ class: 'cm-dt-active-block' }),
        })
      }

      // Check inline HTML tags (<u>, <mark>), inline math ($...$), and HTML comments (<!--...-->)
      const lineText = line.text
      const touchedLine = selectionTouches(state, line.from, line.to)

      // Task checkbox widget
      const taskMatch = /^(\s*[-*+]\s+)(\[[ xX]\])(\s+)/.exec(lineText)
      if (taskMatch) {
        const boxStart = line.from + taskMatch[1].length
        const boxEnd = boxStart + 3
        if (!selectionTouches(state, boxStart, boxEnd)) {
          items.push({
            from: boxStart,
            to: boxEnd,
            isReplace: true,
            deco: Decoration.replace({
              widget: new TaskCheckboxWidget(
                taskMatch[2].toLowerCase() === '[x]',
                boxStart
              ),
            }),
          })
        }
      } else {
        // Bullet list marker
        const bulletMatch = /^(\s*)([-*+])(\s+)/.exec(lineText)
        if (bulletMatch) {
          const markStart = line.from + bulletMatch[1].length
          const markEnd = markStart + 1
          if (!selectionTouches(state, markStart, markEnd)) {
            items.push({
              from: markStart,
              to: markEnd,
              isReplace: true,
              deco: Decoration.replace({
                widget: new BulletMarkerWidget(),
              }),
            })
          }
        }
      }

      // <u>...</u>
      for (const m of lineText.matchAll(/<u>([\s\S]*?)<\/u>/g)) {
        const start = line.from + (m.index ?? 0)
        const end = start + m[0].length
        items.push({
          from: start + 3,
          to: end - 4,
          deco: Decoration.mark({ class: 'cm-dt-underline' }),
        })
        if (!selectionTouches(state, start, end)) {
          items.push({ from: start, to: start + 3, deco: Decoration.replace({}), isReplace: true })
          items.push({ from: end - 4, to: end, deco: Decoration.replace({}), isReplace: true })
        } else {
          items.push({ from: start, to: start + 3, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
          items.push({ from: end - 4, to: end, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
        }
      }

      // <mark>...</mark>
      for (const m of lineText.matchAll(/<mark>([\s\S]*?)<\/mark>/g)) {
        const start = line.from + (m.index ?? 0)
        const end = start + m[0].length
        items.push({
          from: start + 6,
          to: end - 7,
          deco: Decoration.mark({ class: 'cm-dt-highlight' }),
        })
        if (!selectionTouches(state, start, end)) {
          items.push({ from: start, to: start + 6, deco: Decoration.replace({}), isReplace: true })
          items.push({ from: end - 7, to: end, deco: Decoration.replace({}), isReplace: true })
        } else {
          items.push({ from: start, to: start + 6, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
          items.push({ from: end - 7, to: end, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
        }
      }

      // Inline math $...$ (avoid $$)
      if (!/^\s*\$\$/.test(lineText)) {
        for (const m of lineText.matchAll(/(?<![\\$])\$([^$\n]+?)\$(?!\$)/g)) {
          const start = line.from + (m.index ?? 0)
          const end = start + m[0].length
          if (!selectionTouches(state, start, end)) {
            items.push({
              from: start,
              to: end,
              isReplace: true,
              deco: Decoration.replace({
                widget: new MathWidget(m[1], false, start + 1),
              }),
            })
          }
        }
      }

      // HTML comments like <!--m_ULID--> in Memory docs
      if (!touchedLine) {
        for (const m of lineText.matchAll(/<!--\s*m_[0-9A-Za-z]+\s*-->/g)) {
          const start = line.from + (m.index ?? 0)
          const end = start + m[0].length
          if (!selectionTouches(state, start, end)) {
            items.push({ from: start, to: end, deco: Decoration.replace({}), isReplace: true })
          }
        }
      }

      pos = line.to + 1
    }

    // Syntax-tree driven decorations (Headings, Blockquotes, Code, Inline formatting, Links)
    tree.iterate({
      from: visFrom,
      to: visTo,
      enter(node) {
        const name = node.name
        const nodeTouched = selectionTouches(state, node.from, node.to)

        // Headings H1-H6
        if (name.startsWith('ATXHeading')) {
          const level = Number(name.slice('ATXHeading'.length)) || 1
          const line = doc.lineAt(node.from)
          const active = selectionTouches(state, line.from, line.to)
          items.push({
            from: line.from,
            to: line.from,
            deco: Decoration.line({
              class: active
                ? `cm-dt-h cm-dt-h${level} cm-dt-h-active`
                : `cm-dt-h cm-dt-h${level}`,
              attributes: active ? { 'data-heading-badge': `H${level}` } : undefined,
            }),
          })
          return
        }

        if (name === 'HeaderMark') {
          const line = doc.lineAt(node.from)
          if (!selectionTouches(state, line.from, line.to)) {
            const nextChar = doc.sliceString(node.to, node.to + 1)
            const hideTo = nextChar === ' ' ? node.to + 1 : node.to
            items.push({ from: node.from, to: hideTo, deco: Decoration.replace({}), isReplace: true })
          } else {
            items.push({ from: node.from, to: node.to, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
          }
          return
        }

        if (name === 'Blockquote') {
          const startLine = doc.lineAt(node.from).number
          const endLine = doc.lineAt(node.to).number
          for (let ln = startLine; ln <= endLine; ln += 1) {
            const l = doc.line(ln)
            items.push({
              from: l.from,
              to: l.from,
              deco: Decoration.line({ class: 'cm-dt-quote-line' }),
            })
          }
          return
        }

        if (name === 'QuoteMark') {
          const line = doc.lineAt(node.from)
          if (!selectionTouches(state, line.from, line.to)) {
            const nextChar = doc.sliceString(node.to, node.to + 1)
            const hideTo = nextChar === ' ' ? node.to + 1 : node.to
            items.push({ from: node.from, to: hideTo, deco: Decoration.replace({}), isReplace: true })
          } else {
            items.push({ from: node.from, to: node.to, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
          }
          return
        }

        if (name === 'FencedCode') {
          const startLine = doc.lineAt(node.from).number
          const endLine = doc.lineAt(node.to).number
          const firstLineText = doc.line(startLine).text
          if (isDeepTutorFenceLine(firstLineText) || /^\s*(`{3,}|~{3,})\s*mermaid\s*$/i.test(firstLineText)) {
            return false
          }
          for (let ln = startLine; ln <= endLine; ln += 1) {
            const l = doc.line(ln)
            const cls =
              ln === startLine
                ? 'cm-dt-code-line cm-dt-code-start'
                : ln === endLine
                  ? 'cm-dt-code-line cm-dt-code-end'
                  : 'cm-dt-code-line'
            items.push({
              from: l.from,
              to: l.from,
              deco: Decoration.line({ class: cls }),
            })
          }
          return
        }

        if (name === 'StrongEmphasis') {
          items.push({
            from: node.from,
            to: node.to,
            deco: Decoration.mark({ class: 'cm-dt-strong' }),
          })
          return
        }

        if (name === 'Emphasis') {
          items.push({
            from: node.from,
            to: node.to,
            deco: Decoration.mark({ class: 'cm-dt-em' }),
          })
          return
        }

        if (name === 'Strikethrough') {
          items.push({
            from: node.from,
            to: node.to,
            deco: Decoration.mark({ class: 'cm-dt-strike' }),
          })
          return
        }

        if (name === 'InlineCode') {
          items.push({
            from: node.from,
            to: node.to,
            deco: Decoration.mark({ class: 'cm-dt-inline-code' }),
          })
          return
        }

        if (
          name === 'EmphasisMark' ||
          name === 'StrikethroughMark' ||
          name === 'CodeMark'
        ) {
          const parent = node.node.parent
          if (parent && parent.name !== 'FencedCode') {
            if (!selectionTouches(state, parent.from, parent.to)) {
              items.push({ from: node.from, to: node.to, deco: Decoration.replace({}), isReplace: true })
            } else {
              items.push({ from: node.from, to: node.to, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
            }
          }
          return
        }

        if (name === 'Link') {
          const urlNode = node.node.getChild('URL')
          const href = urlNode ? doc.sliceString(urlNode.from, urlNode.to) : ''
          items.push({
            from: node.from,
            to: node.to,
            deco: Decoration.mark({
              class: 'cm-dt-link',
              attributes: href ? { 'data-href': href } : undefined,
            }),
          })
          let child = node.node.firstChild
          while (child) {
            if (child.name === 'LinkMark' || child.name === 'URL') {
              if (!nodeTouched) {
                items.push({ from: child.from, to: child.to, deco: Decoration.replace({}), isReplace: true })
              } else {
                items.push({ from: child.from, to: child.to, deco: Decoration.mark({ class: 'cm-dt-syntax' }) })
              }
            }
            child = child.nextSibling
          }
          return
        }
      },
    })
  }

  // RangeSet requires decorations sorted by (from, startSide, to).
  items.sort((a, b) => a.from - b.from || a.deco.startSide - b.deco.startSide || a.to - b.to)
  const builder = new RangeSetBuilder<Decoration>()
  let lastReplaceTo = -1
  for (const item of items) {
    if (item.isReplace) {
      if (item.from >= item.to || item.from < lastReplaceTo) {
        continue
      }
      lastReplaceTo = item.to
    }
    builder.add(item.from, item.to, item.deco)
  }
  return builder.finish()
}

export const livePreviewInlinePlugin = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet

    constructor(view: EditorView) {
      this.decorations = buildInlineLivePreviewDecorations(view)
    }

    update(update: ViewUpdate) {
      const mouseSelecting = update.state.field(mouseSelectingField, false)
      const mouseSelectingChanged = update.transactions.some(tr =>
        tr.effects.some(effect => effect.is(setMouseSelectingEffect))
      )
      if (mouseSelecting && !update.docChanged && !update.viewportChanged) {
        return
      }
      if (
        update.docChanged ||
        update.selectionSet ||
        update.viewportChanged ||
        mouseSelectingChanged
      ) {
        this.decorations = buildInlineLivePreviewDecorations(update.view)
      }
    }
  },
  {
    decorations: v => v.decorations,
  }
)
