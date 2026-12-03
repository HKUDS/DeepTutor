import type { NoteBlock } from '@/lib/notes-api'
import { inlineText } from './threads'

export interface NoteStats {
  words: number
  characters: number
}

const TEXT_BLOCK_TYPES = new Set([
  'paragraph',
  'heading',
  'toggleHeading',
  'bulletListItem',
  'numberedListItem',
  'toggleListItem',
  'checkListItem',
  'quote',
  'callout',
  'codeBlock',
])

const CJK_CHAR_RE = /[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]/g
const NON_CJK_WORD_RE = /[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*/g

function extractBlockText(block: NoteBlock, parts: string[]): void {
  if (block.type === 'table') {
    const table = block.content as { rows?: { cells?: unknown[] }[] } | undefined
    for (const row of table?.rows || []) {
      for (const cell of row.cells || []) {
        const raw =
          cell && typeof cell === 'object' && 'content' in cell
            ? (cell as { content: unknown }).content
            : cell
        const text = typeof raw === 'string' ? raw : inlineText(raw)
        if (text) parts.push(text)
      }
    }
  } else if (TEXT_BLOCK_TYPES.has(block.type)) {
    const text = typeof block.content === 'string' ? block.content : inlineText(block.content)
    if (text) parts.push(text)
  }

  for (const child of block.children || []) {
    extractBlockText(child, parts)
  }
}

/** Count CJK characters individually and Latin/numeric tokens as words, plus non-newline characters. */
export function countNoteText(
  blocks: NoteBlock[] | null | undefined,
  title = ''
): NoteStats {
  const parts: string[] = []
  if (title.trim()) parts.push(title)
  for (const block of blocks || []) {
    extractBlockText(block, parts)
  }

  const combined = parts.join('\n')
  if (!combined) return { words: 0, characters: 0 }

  const cjkMatches = combined.match(CJK_CHAR_RE)
  const cjkCount = cjkMatches ? cjkMatches.length : 0
  const withoutCjk = combined.replace(CJK_CHAR_RE, ' ')
  const latinMatches = withoutCjk.match(NON_CJK_WORD_RE)
  const latinCount = latinMatches ? latinMatches.length : 0

  return {
    words: cjkCount + latinCount,
    characters: combined.replace(/[\r\n]/g, '').length,
  }
}
