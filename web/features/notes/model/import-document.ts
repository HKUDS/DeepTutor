import type { TextItem } from 'pdfjs-dist/types/src/display/api'
import { importCoWriterDocx } from '@/lib/co-writer-api'
import { noteRequest, type NoteBlock, type NotePage } from '@/lib/notes-api'
import { loadPdfjs, pdfjsCMapUrl, pdfjsWasmUrl } from '@/lib/pdfjs-loader'
import { randomUuid } from '@/lib/random-uuid'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { safeNoteUrl } from './urls'

export type ImportProgress = { label: string; page?: number; pages?: number }
type ReportProgress = (progress: ImportProgress) => void

const MEDIA_BLOCK_TYPES = new Set(['image', 'video', 'audio', 'file'])

// Local file imports have no base URL. Unwrap unresolved links, normalize valid
// URLs so frontend and backend checks stay aligned, and downgrade blocks with
// unsupported local media URLs to plain text paragraphs instead of failing 400.
export function sanitizeImportedBlocks(blocks: NoteBlock[]): NoteBlock[] {
  const inline = (items: unknown[]): unknown[] =>
    items.flatMap(item => {
      if (!item || typeof item !== 'object') return [item]
      const link = item as { type?: string; href?: unknown; content?: unknown[] }
      if (link.type !== 'link') return [item]
      const children = Array.isArray(link.content) ? inline(link.content) : []
      const href = safeNoteUrl(link.href)
      return href ? [{ ...link, href, content: children }] : children
    })

  return blocks.map(block => {
    const props = block.props && typeof block.props === 'object' ? { ...block.props } : {}
    const children = Array.isArray(block.children) ? sanitizeImportedBlocks(block.children) : []

    let degradedMediaLabel: string | null = null
    for (const key of ['url', 'sourceUrl'] as const) {
      if (!(key in props)) continue
      const raw = props[key]
      if (raw === '') continue
      const safe = safeNoteUrl(raw)
      if (safe) {
        props[key] = safe
      } else if (key === 'url' && MEDIA_BLOCK_TYPES.has(block.type)) {
        const caption = typeof props.caption === 'string' ? props.caption.trim() : ''
        const name = typeof props.name === 'string' ? props.name.trim() : ''
        const fallback = typeof raw === 'string' ? raw.trim() : ''
        degradedMediaLabel = caption || name || fallback
      } else {
        delete props[key]
      }
    }

    if (degradedMediaLabel !== null) {
      return {
        id: block.id || randomUuid(),
        type: 'paragraph',
        props: {},
        content: degradedMediaLabel ? [{ type: 'text', text: degradedMediaLabel, styles: {} }] : [],
        children,
      }
    }

    let content = block.content
    if (Array.isArray(content)) {
      content = inline(content)
    } else if (block.type === 'table' && content && typeof content === 'object') {
      const table = content as { rows?: { cells: (unknown[] | { content: unknown[] })[] }[] }
      if (Array.isArray(table.rows)) {
        content = {
          ...table,
          rows: table.rows.map(row => ({
            ...row,
            cells: row.cells.map(cell =>
              Array.isArray(cell) ? inline(cell) : { ...cell, content: inline(cell.content) }
            ),
          })),
        }
      }
    }

    return { ...block, props, content, children }
  })
}

function pdfParagraphs(items: TextItem[]): string[] {
  const paragraphs: string[] = []
  let text = ''
  let previous: TextItem | undefined
  for (const item of items) {
    if (!item.str) continue
    if (previous) {
      const gap = Math.abs(item.transform[5] - previous.transform[5])
      const height = Math.max(previous.height, item.height)
      if (height && gap > height * 1.6) {
        if (text.trim()) paragraphs.push(text.trim())
        text = ''
      } else if (previous.hasEOL || gap > height / 2) {
        text += '\n'
      }
    }
    text += item.str
    previous = item
  }
  if (text.trim()) paragraphs.push(text.trim())
  return paragraphs
}

async function pdfBlocks(file: File, report?: ReportProgress): Promise<NoteBlock[]> {
  const pdfjs = await loadPdfjs()
  const task = pdfjs.getDocument({
    data: await file.arrayBuffer(),
    cMapUrl: pdfjsCMapUrl(),
    cMapPacked: true,
    wasmUrl: pdfjsWasmUrl(),
  })
  const blocks: NoteBlock[] = []
  try {
    const pdf = await task.promise
    for (let number = 1; number <= pdf.numPages; number++) {
      const page = await pdf.getPage(number)
      const { items } = await page.getTextContent()
      for (const text of pdfParagraphs(items.filter((item): item is TextItem => 'str' in item))) {
        blocks.push({
          id: randomUuid(),
          type: 'paragraph',
          props: {},
          content: [{ type: 'text', text, styles: {} }],
          children: [],
        })
      }
      page.cleanup()
      report?.({ label: 'Processing…', page: number, pages: pdf.numPages })
    }
    return blocks
  } finally {
    await task.destroy()
  }
}

export async function importNoteDocument(
  file: File,
  t: (key: string) => string,
  report?: ReportProgress
) {
  const workspace = activeWorkspaceId()
  const extension = file.name.split('.').pop()?.toLowerCase()
  if (extension === 'docx') {
    report?.({ label: 'Processing…' })
    return importCoWriterDocx(file)
  }
  let blocks: NoteBlock[]
  if (extension === 'pdf') {
    blocks = await pdfBlocks(file, report)
    if (!blocks.length)
      throw new Error(t('No text was found in this PDF. For a scan, run OCR first.'))
  } else if (extension === 'md' || extension === 'markdown') {
    const { parseLegacyNoteContent } = await import('../components/NoteEditor')
    blocks = sanitizeImportedBlocks(
      parseLegacyNoteContent((await file.text()).replace(/\r\n?/g, '\n'))
    )
    if (!blocks.length) throw new Error(t('The Markdown file is empty.'))
  } else {
    throw new Error(t('Choose a Word, Markdown or PDF document.'))
  }
  if (workspace !== activeWorkspaceId()) throw new Error(t('Cancelled'))
  report?.({ label: 'Saving…' })
  return noteRequest<NotePage>('', { title: file.name.replace(/\.[^.]+$/, ''), blocks })
}
