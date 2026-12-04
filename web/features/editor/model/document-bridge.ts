import type { NoteBlock } from '@/lib/notes-api'
import { blockPreview } from '../../notes/model/blocks'
import { safeNoteUrl } from '../../notes/model/urls'

export const DEEPTUTOR_BLOCK_FENCE_LANG = 'deeptutor-block'

const STANDARD_MARKDOWN_BLOCK_TYPES = new Set([
  'paragraph',
  'heading',
  'bulletListItem',
  'numberedListItem',
  'checkListItem',
  'toggleListItem',
  'codeBlock',
  'quote',
  'blockquote',
  'divider',
  'table',
  'image',
  'math',
])

const createBlockId = () =>
  typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `note-${Math.random().toString(36).slice(2, 10)}`

function hasRichDescendant(block: NoteBlock): boolean {
  if (!STANDARD_MARKDOWN_BLOCK_TYPES.has(block.type)) return true
  if (Array.isArray(block.children)) {
    return block.children.some(child => hasRichDescendant(child))
  }
  return false
}

export function isRichNoteBlock(block: NoteBlock): boolean {
  return hasRichDescendant(block)
}

function serializeInlineContent(value: unknown): string {
  if (typeof value === 'string') return value
  if (!Array.isArray(value)) return ''
  return value
    .map(raw => {
      if (!raw || typeof raw !== 'object') return ''
      const item = raw as {
        type?: string
        text?: string
        href?: string
        content?: unknown
        props?: Record<string, unknown>
        styles?: Record<string, unknown>
      }
      if (item.type === 'inlineMath') {
        return `$${String(item.props?.formula || '')}$`
      }
      if (item.type === 'noteDate') {
        return String(item.props?.date || '')
      }
      if (item.type === 'pageLink') {
        return `[${String(item.props?.title || '')}](/co-writer/${String(item.props?.pageId || '')})`
      }

      let text =
        typeof item.text === 'string' ? item.text : serializeInlineContent(item.content)

      const styles = item.styles || {}
      if (styles.code) text = `\`${text}\``
      if (styles.bold) text = `**${text}**`
      if (styles.italic) text = `*${text}*`
      if (styles.strike) text = `~~${text}~~`
      if (styles.underline) text = `<u>${text}</u>`
      if (styles.highlight || styles.mark || styles.backgroundColor) {
        text = `<mark>${text}</mark>`
      }

      if (item.type === 'link') {
        const href = safeNoteUrl(item.href)
        if (href) {
          text = `[${text}](${href})`
        }
      }
      return text
    })
    .join('')
}

function serializeStandardSingleBlock(block: NoteBlock, orderedIndex = 1): string {
  const props = block.props || {}
  const text = serializeInlineContent(block.content)

  switch (block.type) {
    case 'heading': {
      const level = Math.max(1, Math.min(6, Number(props.level) || 1))
      return `${'#'.repeat(level)} ${text}`.trimEnd()
    }
    case 'bulletListItem':
    case 'toggleListItem':
      return `- ${text}`
    case 'numberedListItem':
      return `${orderedIndex}. ${text}`
    case 'checkListItem':
      return `- [${props.checked ? 'x' : ' '}] ${text}`
    case 'quote':
    case 'blockquote':
      return (text || '')
        .split('\n')
        .map(line => `> ${line}`)
        .join('\n')
    case 'math':
      return `$$\n${String(props.formula || '')}\n$$`
    case 'divider':
      return '---'
    case 'codeBlock': {
      const fence = '`'.repeat(
        Math.max(3, ...[...text.matchAll(/`+/g)].map(m => m[0].length + 1))
      )
      return `${fence}${String(props.language || '')}\n${text}\n${fence}`
    }
    case 'table': {
      const content = block.content as { rows?: { cells: unknown[] }[] } | undefined
      const rows = content?.rows || []
      if (!rows.length) return ''
      const lines = rows.map(
        row =>
          '| ' +
          row.cells
            .map(cell =>
              serializeInlineContent(
                cell && typeof cell === 'object' && 'content' in cell
                  ? (cell as { content: unknown }).content
                  : cell
              )
                .replaceAll('|', '\\|')
                .replaceAll('\n', '<br>')
            )
            .join(' | ') +
          ' |'
      )
      lines.splice(1, 0, '| ' + rows[0].cells.map(() => '---').join(' | ') + ' |')
      return lines.join('\n')
    }
    case 'image':
      return `![${String(props.caption || props.name || '')}](${safeNoteUrl(props.url) || ''})`
    case 'paragraph':
    default:
      return text
  }
}

function serializeStandardBlockWithChildren(
  block: NoteBlock,
  depth = 0,
  orderedIndex = 1
): string {
  const indent = '  '.repeat(depth)
  const own = serializeStandardSingleBlock(block, orderedIndex)
  const prefixed = own
    .split('\n')
    .map((line, index) => {
      if (index === 0 || !line) return `${indent}${line}`
      if (block.type === 'codeBlock' || block.type === 'math' || block.type === 'table') {
        return line
      }
      return `${indent}${line}`
    })
    .join('\n')

  if (!Array.isArray(block.children) || block.children.length === 0) {
    return prefixed
  }

  let childOrderedCounter = 0
  const childrenText = block.children
    .map(child => {
      if (child.type === 'numberedListItem') {
        childOrderedCounter += 1
      } else {
        childOrderedCounter = 0
      }
      return serializeStandardBlockWithChildren(
        child,
        depth + 1,
        childOrderedCounter || 1
      )
    })
    .filter(Boolean)
    .join('\n')
  return childrenText ? `${prefixed}\n${childrenText}` : prefixed
}

export function serializeDeepTutorBlockFence(block: NoteBlock): string {
  const normalized: NoteBlock = {
    id: block.id || createBlockId(),
    type: block.type,
    props: block.props && typeof block.props === 'object' ? block.props : {},
    ...(block.content !== undefined ? { content: block.content } : {}),
    children: Array.isArray(block.children) ? block.children : [],
  }
  return `\`\`\`${DEEPTUTOR_BLOCK_FENCE_LANG}\n${JSON.stringify(normalized)}\n\`\`\``
}

export function parseDeepTutorBlockJson(raw: string): NoteBlock | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  try {
    const parsed = JSON.parse(trimmed) as Partial<NoteBlock> | null
    if (!parsed || typeof parsed !== 'object' || typeof parsed.type !== 'string' || !parsed.type) {
      return null
    }
    return {
      id: typeof parsed.id === 'string' && parsed.id ? parsed.id : createBlockId(),
      type: parsed.type,
      props:
        parsed.props && typeof parsed.props === 'object' && !Array.isArray(parsed.props)
          ? parsed.props
          : {},
      ...(parsed.content !== undefined ? { content: parsed.content } : {}),
      children: Array.isArray(parsed.children) ? parsed.children : [],
    }
  } catch {
    return null
  }
}

/**
 * Lossless conversion from DeepTutor NoteBlock[] into a single Markdown
 * document. Standard Markdown blocks serialize cleanly; rich DeepTutor blocks
 * serialize as ```deeptutor-block fenced JSON blocks.
 */
export function noteBlocksToMarkdown(blocks: NoteBlock[]): string {
  if (!blocks.length) return ''
  const parts: string[] = []
  let orderedCounter = 0

  for (const block of blocks) {
    if (isRichNoteBlock(block)) {
      orderedCounter = 0
      parts.push(serializeDeepTutorBlockFence(block))
      continue
    }

    if (block.type === 'numberedListItem') {
      orderedCounter += 1
    } else {
      orderedCounter = 0
    }
    parts.push(serializeStandardBlockWithChildren(block, 0, orderedCounter || 1))
  }

  return parts.join('\n\n')
}

export function parseInlineMarkdown(text: string): Record<string, unknown>[] {
  if (!text) return []
  const items: Record<string, unknown>[] = []
  const tokenRegex =
    /(`[^`\n]+`|\[([^\]\n]+)\]\(([^)\s]+)\)|<u>([\s\S]*?)<\/u>|<mark>([\s\S]*?)<\/mark>|\*\*([^*\n]+)\*\*|__([^_\n]+)__|~~([^~\n]+)~~|\*([^*\n]+)\*|_([^_\n]+)_|\$([^$\n]+)\$)/g

  let lastIndex = 0
  let match: RegExpExecArray | null

  const pushPlain = (plain: string) => {
    if (!plain) return
    const prev = items[items.length - 1]
    if (
      prev &&
      prev.type === 'text' &&
      prev.styles &&
      Object.keys(prev.styles as Record<string, unknown>).length === 0
    ) {
      prev.text = `${String(prev.text || '')}${plain}`
      return
    }
    items.push({ type: 'text', text: plain, styles: {} })
  }

  while ((match = tokenRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      pushPlain(text.slice(lastIndex, match.index))
    }

    const full = match[0]
    if (full.startsWith('`')) {
      items.push({ type: 'text', text: full.slice(1, -1), styles: { code: true } })
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const label = match[2]
      const href = match[3]
      const safe = safeNoteUrl(href)
      if (safe) {
        items.push({
          type: 'link',
          href: safe,
          content: [{ type: 'text', text: label, styles: {} }],
        })
      } else {
        pushPlain(full)
      }
    } else if (match[4] !== undefined) {
      items.push({ type: 'text', text: match[4], styles: { underline: true } })
    } else if (match[5] !== undefined) {
      items.push({ type: 'text', text: match[5], styles: { highlight: true } })
    } else if (match[6] !== undefined || match[7] !== undefined) {
      items.push({ type: 'text', text: match[6] ?? match[7], styles: { bold: true } })
    } else if (match[8] !== undefined) {
      items.push({ type: 'text', text: match[8], styles: { strike: true } })
    } else if (match[9] !== undefined || match[10] !== undefined) {
      items.push({ type: 'text', text: match[9] ?? match[10], styles: { italic: true } })
    } else if (match[11] !== undefined) {
      items.push({ type: 'inlineMath', props: { formula: match[11] } })
    }

    lastIndex = tokenRegex.lastIndex
  }

  if (lastIndex < text.length) {
    pushPlain(text.slice(lastIndex))
  }

  return items
}

function parseTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  const cells: string[] = []
  let current = ''
  for (let i = 0; i < trimmed.length; i++) {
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

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed.includes('-')) return false
  const stripped = trimmed.replace(/^\|/, '').replace(/\|$/, '')
  const parts = stripped.split('|').map(part => part.trim())
  return parts.length > 0 && parts.every(part => /^:?-{3,}:?$/.test(part))
}

function signatureForBlock(block: NoteBlock): string {
  if (isRichNoteBlock(block)) {
    return `rich:${block.type}:${block.id}`
  }
  return `${block.type}:${blockPreview(block).trim()}`
}

function areBlockTypesCompatible(prevType: string, nextType: string): boolean {
  if (prevType === nextType) return true
  if (
    (prevType === 'paragraph' && nextType === 'heading') ||
    (prevType === 'heading' && nextType === 'paragraph')
  ) {
    return true
  }
  if (
    (prevType === 'quote' && nextType === 'blockquote') ||
    (prevType === 'blockquote' && nextType === 'quote')
  ) {
    return true
  }
  if (
    (prevType === 'bulletListItem' && nextType === 'toggleListItem') ||
    (prevType === 'toggleListItem' && nextType === 'bulletListItem')
  ) {
    return true
  }
  return false
}

function assignStableIds(
  parsed: NoteBlock[],
  previousBlocks: NoteBlock[] = []
): NoteBlock[] {
  if (!previousBlocks.length) return parsed

  const prevIdSet = new Set(previousBlocks.map(prev => prev.id))
  const usedIds = new Set<string>()
  const bucketsBySig = new Map<string, string[]>()

  for (const block of parsed) {
    if (isRichNoteBlock(block) && prevIdSet.has(block.id)) {
      usedIds.add(block.id)
    }
  }

  for (const prev of previousBlocks) {
    if (usedIds.has(prev.id)) continue
    const sig = signatureForBlock(prev)
    const list = bucketsBySig.get(sig) || []
    list.push(prev.id)
    bucketsBySig.set(sig, list)
  }

  const assigned = parsed.map(block => {
    if (isRichNoteBlock(block) && prevIdSet.has(block.id)) {
      return { ...block }
    }
    const sig = signatureForBlock(block)
    const matches = bucketsBySig.get(sig)
    if (matches && matches.length > 0) {
      const reused = matches.shift()!
      usedIds.add(reused)
      return { ...block, id: reused }
    }
    return { ...block }
  })

  for (let i = 0; i < assigned.length; i++) {
    const cur = assigned[i]
    if (usedIds.has(cur.id)) continue
    const prevAtSameIndex = previousBlocks[i]
    if (
      prevAtSameIndex &&
      !usedIds.has(prevAtSameIndex.id) &&
      areBlockTypesCompatible(prevAtSameIndex.type, cur.type)
    ) {
      usedIds.add(prevAtSameIndex.id)
      assigned[i] = { ...cur, id: prevAtSameIndex.id }
    }
  }

  return assigned
}

export interface ParsedMarkdownBlockSpan {
  block: NoteBlock
  fromLine: number // 1-based inclusive
  toLine: number // 1-based inclusive
}

/**
 * Parses Markdown into NoteBlock[] alongside 1-based line spans so the editor
 * can map cursor positions and line numbers directly to block IDs.
 */
export function parseMarkdownWithSpans(
  markdown: string,
  previousBlocks?: NoteBlock[]
): ParsedMarkdownBlockSpan[] {
  const normalized = markdown.replace(/\r\n?/g, '\n')
  if (!normalized.trim()) {
    const reusedId =
      previousBlocks?.length === 1 && previousBlocks[0].type === 'paragraph'
        ? previousBlocks[0].id
        : createBlockId()
    return [
      {
        block: {
          id: reusedId,
          type: 'paragraph',
          props: {},
          content: [],
          children: [],
        },
        fromLine: 1,
        toLine: Math.max(1, normalized.split('\n').length),
      },
    ]
  }

  const lines = normalized.split('\n')
  const rawSpans: ParsedMarkdownBlockSpan[] = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i += 1
      continue
    }

    const startLine = i + 1

    const singleMath = /^\s*\$\$(.+?)\$\$\s*$/.exec(line)
    if (singleMath) {
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'math',
          props: { formula: singleMath[1].trim() },
          children: [],
        },
        fromLine: startLine,
        toLine: startLine,
      })
      i += 1
      continue
    }

    if (/^\s*\$\$\s*$/.test(line)) {
      const end = lines.findIndex((next, idx) => idx > i && /^\s*\$\$\s*$/.test(next))
      if (end > i) {
        rawSpans.push({
          block: {
            id: createBlockId(),
            type: 'math',
            props: { formula: lines.slice(i + 1, end).join('\n') },
            children: [],
          },
          fromLine: startLine,
          toLine: end + 1,
        })
        i = end + 1
        continue
      }
    }

    const fence = /^\s*(`{3,}|~{3,})(.*)$/.exec(line)
    if (fence) {
      const fenceChar = fence[1][0]
      const fenceLen = fence[1].length
      const language = fence[2].trim()
      const closeRe = new RegExp(`^\\s*${fenceChar}{${fenceLen},}\\s*$`)
      let end = i + 1
      while (end < lines.length && !closeRe.test(lines[end])) end += 1
      const body = lines.slice(i + 1, end).join('\n')
      const toLine = end < lines.length ? end + 1 : lines.length

      if (language === DEEPTUTOR_BLOCK_FENCE_LANG) {
        const parsedRich = parseDeepTutorBlockJson(body)
        if (parsedRich) {
          rawSpans.push({ block: parsedRich, fromLine: startLine, toLine })
          i = end < lines.length ? end + 1 : lines.length
          continue
        }
      }

      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'codeBlock',
          props: { language },
          content: body ? [{ type: 'text', text: body, styles: {} }] : [],
          children: [],
        },
        fromLine: startLine,
        toLine,
      })
      i = end < lines.length ? end + 1 : lines.length
      continue
    }

    const heading = /^\s{0,3}(#{1,6})(?:\s+(.*)|\s*)$/.exec(line)
    if (heading) {
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'heading',
          props: { level: heading[1].length },
          content: parseInlineMarkdown((heading[2] || '').trimEnd()),
          children: [],
        },
        fromLine: startLine,
        toLine: startLine,
      })
      i += 1
      continue
    }

    if (/^\s{0,3}(?:([-*_])\s*){3,}$/.test(line)) {
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'divider',
          props: {},
          children: [],
        },
        fromLine: startLine,
        toLine: startLine,
      })
      i += 1
      continue
    }

    if (/^\s*>\s?/.test(line)) {
      const quoteLines: string[] = []
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s*>\s?/, ''))
        i += 1
      }
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'quote',
          props: {},
          content: parseInlineMarkdown(quoteLines.join('\n')),
          children: [],
        },
        fromLine: startLine,
        toLine: i,
      })
      continue
    }

    if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const tableLines: string[] = [line]
      i += 2
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
        tableLines.push(lines[i])
        i += 1
      }
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'table',
          props: {},
          content: {
            type: 'tableContent',
            rows: tableLines.map(rowLine => ({
              cells: parseTableRow(rowLine).map(cell =>
                parseInlineMarkdown(cell.replaceAll('<br>', '\n'))
              ),
            })),
          },
          children: [],
        },
        fromLine: startLine,
        toLine: i,
      })
      continue
    }

    const imageMatch = /^\s*!\[([^\]]*)\]\(([^)\s]+)\)\s*$/.exec(line)
    if (imageMatch) {
      const url = safeNoteUrl(imageMatch[2])
      if (url) {
        rawSpans.push({
          block: {
            id: createBlockId(),
            type: 'image',
            props: {
              url,
              caption: imageMatch[1] || '',
              name: imageMatch[1] || '',
            },
            children: [],
          },
          fromLine: startLine,
          toLine: startLine,
        })
        i += 1
        continue
      }
    }

    const checkMatch = /^\s*[-*+]\s+\[([ xX])\]\s+(.*)$/.exec(line)
    if (checkMatch) {
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'checkListItem',
          props: { checked: checkMatch[1].toLowerCase() === 'x' },
          content: parseInlineMarkdown(checkMatch[2]),
          children: [],
        },
        fromLine: startLine,
        toLine: startLine,
      })
      i += 1
      continue
    }

    const bulletMatch = /^\s*[-*+]\s+(.*)$/.exec(line)
    if (bulletMatch) {
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'bulletListItem',
          props: {},
          content: parseInlineMarkdown(bulletMatch[1]),
          children: [],
        },
        fromLine: startLine,
        toLine: startLine,
      })
      i += 1
      continue
    }

    const orderedMatch = /^\s*\d+[.)]\s+(.*)$/.exec(line)
    if (orderedMatch) {
      rawSpans.push({
        block: {
          id: createBlockId(),
          type: 'numberedListItem',
          props: {},
          content: parseInlineMarkdown(orderedMatch[1]),
          children: [],
        },
        fromLine: startLine,
        toLine: startLine,
      })
      i += 1
      continue
    }

    const paraLines: string[] = [line]
    i += 1
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s{0,3}(?:#{1,6}(?:\s|$)|[-*+]\s|\d+[.)]\s|>\s?|(`{3,}|~{3,})|\$\$|(?:[-*_]\s*){3,}$)/.test(
        lines[i]
      ) &&
      !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
    ) {
      paraLines.push(lines[i])
      i += 1
    }

    rawSpans.push({
      block: {
        id: createBlockId(),
        type: 'paragraph',
        props: {},
        content: parseInlineMarkdown(paraLines.join('\n')),
        children: [],
      },
      fromLine: startLine,
      toLine: i,
    })
  }

  const stabilized = assignStableIds(
    rawSpans.map(s => s.block),
    previousBlocks
  )
  return rawSpans.map((span, idx) => ({
    ...span,
    block: stabilized[idx],
  }))
}

export function markdownToNoteBlocks(
  markdown: string,
  previousBlocks?: NoteBlock[]
): NoteBlock[] {
  return parseMarkdownWithSpans(markdown, previousBlocks).map(s => s.block)
}
