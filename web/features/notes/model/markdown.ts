import type { NoteBlock } from '@/lib/notes-api'

const wordMath = /(?<!\\)\\\(\\relax ((?:\\[^()\n]|[^\\\n])+)\\\)/g

// Keep Markdown code spans and automatic links from crossing Word math.
function protectWordMath(line: string) {
  if (!line.includes('\\(\\relax ')) return line
  const parts = line.split(wordMath)
  if (parts.length === 1) return line
  for (let i = 1; i < parts.length; i += 2) {
    const source = '\\(\\relax ' + parts[i] + '\\)'
    // Preserve a formula explicitly quoted as inline code.
    if (/(?<!\\)`$/.test(parts[i - 1]) && parts[i + 1].startsWith('`')) {
      parts[i - 1] = parts[i - 1].slice(0, -1)
      parts[i + 1] = parts[i + 1].slice(1)
      parts[i] = '`' + source + '`'
    } else {
      parts[i] = source.replace(/[\\_.]/g, '\\$&')
    }
  }
  return parts
    .map((part, i) =>
      i % 2 ? part : part.replace(/\\`|`+[^`]+`+|`/g, span => (span === '`' ? '\\`' : span))
    )
    .join('')
}

/** Keep editor.md math and diagram fences intact while migrating ordinary Markdown. */
export function parseNoteMarkdown(
  markdown: string,
  parse: (text: string) => NoteBlock[]
): NoteBlock[] {
  const result: NoteBlock[] = []
  const lines = markdown.split('\n')
  let prose: string[] = []
  const flush = () => {
    if (prose.join('\n').trim()) result.push(...parse(prose.join('\n')))
    prose = []
  }
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index]
    const formula = /^\s*\$\$(.*?)\$\$\s*$/.exec(line)
    if (formula) {
      flush()
      result.push({
        id: crypto.randomUUID(),
        type: 'math',
        props: { formula: formula[1] },
        children: [],
      })
      continue
    }
    if (/^\s*\$\$\s*$/.test(line)) {
      const end = lines.findIndex((next, n) => n > index && /^\s*\$\$\s*$/.test(next))
      if (end > index) {
        flush()
        result.push({
          id: crypto.randomUUID(),
          type: 'math',
          props: { formula: lines.slice(index + 1, end).join('\n') },
          children: [],
        })
        index = end
        continue
      }
    }
    const fence = /^\s*(`{3,}|~{3,})(\S*)\s*$/.exec(line)
    if (fence) {
      let end = index + 1
      const close = new RegExp(`^\\s*${fence[1][0]}{${fence[1].length},}\\s*$`)
      while (end < lines.length && !close.test(lines[end])) end++
      if (end < lines.length && ['mermaid', 'flow', 'seq'].includes(fence[2])) {
        flush()
        result.push({
          id: crypto.randomUUID(),
          type: 'learning',
          props: {
            kind: fence[2] === 'mermaid' ? 'mermaid' : 'legacy_diagram',
            markdown: lines.slice(index, end + 1).join('\n'),
            prompt: '',
            data: '{}',
            sourceUrl: '',
          },
          children: [],
        })
      } else prose.push(...lines.slice(index, end + 1))
      index = end
      continue
    }
    prose.push(protectWordMath(line))
  }
  flush()
  const splitInlineMath = (items: unknown[]): unknown[] =>
    items.flatMap(raw => {
      const item = raw as { type: string; text?: string; styles?: Record<string, unknown> }
      if (item.type !== 'text' || item.styles?.code || !item.text) return [raw]
      if (!item.text.includes('$') && !item.text.includes('\\(\\relax ')) return [raw]
      const out: unknown[] = []
      const parts = item.text.split(wordMath)
      for (const [index, part] of parts.entries()) {
        if (index % 2) {
          out.push({ type: 'inlineMath', props: { formula: part } })
          continue
        }
        let cursor = 0
        for (const match of part.matchAll(/(?<![\\$])\$([^$\n]+)\$(?!\$)/g)) {
          if (match.index! > cursor) out.push({ ...item, text: part.slice(cursor, match.index) })
          out.push({ type: 'inlineMath', props: { formula: match[1] } })
          cursor = match.index! + match[0].length
        }
        if (cursor < part.length) out.push({ ...item, text: part.slice(cursor) })
      }
      return out
    })

  const inlineMath = (blocks: NoteBlock[]) =>
    blocks.forEach(block => {
      if (block.type !== 'codeBlock') {
        if (Array.isArray(block.content)) {
          block.content = splitInlineMath(block.content)
        } else if (block.content && typeof block.content === 'object') {
          // BlockNote table cells carry their own inline-content arrays. The
          // top-level walk never reached them, so formulas inside a table
          // stayed literal `$...$` text and rendered as raw LaTeX.
          const table = block.content as {
            type?: string
            rows?: Array<{ cells?: Array<{ content?: unknown }> }>
          }
          if (table.type === 'tableContent' && Array.isArray(table.rows)) {
            for (const row of table.rows) {
              for (const cell of row.cells ?? []) {
                if (Array.isArray(cell.content)) cell.content = splitInlineMath(cell.content)
              }
            }
          }
        }
      }
      if (block.children) inlineMath(block.children)
    })
  inlineMath(result)
  return result
}
