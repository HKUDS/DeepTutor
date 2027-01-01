import { act, render, renderHook, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useNoteImport } from '@/features/notes/components/useNoteImport'
import {
  NOTE_DESTINATION_TTL_MS,
  clearNoteDestination,
  prepareNoteDestination,
  useNoteDestination,
} from '@/features/notes/components/useNoteNavigation'
import { importNoteDocument, sanitizeImportedBlocks } from '@/features/notes/model/import-document'
import { noteRequest, type NoteBlock, type NotePage } from '@/lib/notes-api'
import { loadPdfjs } from '@/lib/pdfjs-loader'

const push = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/lib/notes-api', () => ({ noteRequest: vi.fn() }))
vi.mock('@/lib/pdfjs-loader', () => ({
  loadPdfjs: vi.fn(),
  pdfjsCMapUrl: () => '',
  pdfjsWasmUrl: () => '',
}))

const t = (key: string) => key

beforeEach(() => {
  vi.clearAllMocks()
  clearNoteDestination()
})

it('creates editable headings, lists, links and code from notebook Markdown', async () => {
  const markdown =
    '## Lecture\r\n\r\n- Read [source](https://example.com)\r\n\r\n```js\r\nlet x = 1\r\n```'
  await importNoteDocument(new File([markdown], 'Lecture.md'), t)
  const payload = vi.mocked(noteRequest).mock.calls[0][1]
  expect(payload).toMatchObject({
    title: 'Lecture',
    blocks: [
      { type: 'heading', props: { level: 2 } },
      {
        type: 'bulletListItem',
        content: expect.arrayContaining([
          { type: 'link', href: 'https://example.com', content: expect.any(Array) },
        ]),
      },
      { type: 'codeBlock', content: [expect.objectContaining({ text: 'let x = 1' })] },
    ],
  })
})

it('unwraps relative links and degrades relative Markdown images instead of sending invalid URLs', async () => {
  const markdown =
    'See [Handout](./handout.pdf)\n\n![Plot](./plot.png)\n\n![Remote](https://example.com/chart.png)'
  await importNoteDocument(new File([markdown], 'Notes.md'), t)
  const payload = vi.mocked(noteRequest).mock.calls[0][1] as { title: string; blocks: NoteBlock[] }
  expect(payload.title).toBe('Notes')
  const serialized = JSON.stringify(payload.blocks)
  expect(serialized).toContain('Handout')
  expect(serialized).not.toContain('./handout.pdf')
  expect(serialized).not.toContain('./plot.png')
  expect(payload.blocks).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        type: 'paragraph',
        content: [{ type: 'text', text: 'Plot', styles: {} }],
      }),
      expect.objectContaining({
        type: 'image',
        props: expect.objectContaining({ url: 'https://example.com/chart.png' }),
      }),
    ])
  )
})

it('normalizes trimmed safe URLs and strips unsupported block sourceUrl properties', () => {
  const sanitized = sanitizeImportedBlocks([
    {
      id: 'b1',
      type: 'paragraph',
      props: { sourceUrl: 'relative/path.pdf' },
      content: [
        {
          type: 'link',
          href: '  https://example.com/doc  ',
          content: [{ type: 'text', text: 'Doc', styles: {} }],
        },
        {
          type: 'link',
          href: './local.pdf',
          content: [{ type: 'text', text: 'Local', styles: {} }],
        },
      ],
      children: [],
    },
    {
      id: 'b2',
      type: 'image',
      props: { url: './figure.png', caption: '', name: 'figure.png' },
      children: [],
    },
  ])
  expect(sanitized[0].props).toEqual({})
  expect(sanitized[0].content).toEqual([
    {
      type: 'link',
      href: 'https://example.com/doc',
      content: [{ type: 'text', text: 'Doc', styles: {} }],
    },
    { type: 'text', text: 'Local', styles: {} },
  ])
  expect(sanitized[1]).toMatchObject({
    id: 'b2',
    type: 'paragraph',
    props: {},
    content: [{ type: 'text', text: 'figure.png', styles: {} }],
  })
})

function pdfWithPages(pages: string[][]) {
  const document = {
    numPages: pages.length,
    getPage: async (number: number) => ({
      getTextContent: async () => ({
        items: pages[number - 1].map((str, index) => ({
          str,
          transform: [1, 0, 0, 1, 20, 300 - index * 30],
          height: 12,
          hasEOL: true,
        })),
      }),
      cleanup: vi.fn(),
    }),
  }
  vi.mocked(loadPdfjs).mockResolvedValue({
    getDocument: () => ({ promise: Promise.resolve(document), destroy: vi.fn() }),
  } as unknown as Awaited<ReturnType<typeof loadPdfjs>>)
  return new File(['pdf'], '讲义.pdf')
}

it('imports PDF text as ordered paragraphs and skips image-only pages even without crypto.randomUUID', async () => {
  const originalCrypto = globalThis.crypto
  Object.defineProperty(globalThis, 'crypto', {
    configurable: true,
    value: {
      getRandomValues: (bytes: Uint8Array) => {
        for (let i = 0; i < bytes.length; i += 1) bytes[i] = i + 1
        return bytes
      },
    },
  })
  try {
    const report = vi.fn()
    await importNoteDocument(pdfWithPages([['甲', '乙'], [], ['丙']]), t, report)
    expect(report.mock.calls.map(([progress]) => progress)).toEqual([
      { label: 'Processing…', page: 1, pages: 3 },
      { label: 'Processing…', page: 2, pages: 3 },
      { label: 'Processing…', page: 3, pages: 3 },
      { label: 'Saving…' },
    ])
    expect(noteRequest).toHaveBeenCalledWith('', {
      title: '讲义',
      blocks: ['甲', '乙', '丙'].map(text =>
        expect.objectContaining({
          id: expect.stringMatching(/^[0-9a-f-]{36}$/),
          type: 'paragraph',
          content: [{ type: 'text', text, styles: {} }],
        })
      ),
    })
  } finally {
    Object.defineProperty(globalThis, 'crypto', {
      configurable: true,
      value: originalCrypto,
    })
  }
})

it('explains an image-only PDF without creating a note', async () => {
  await expect(importNoteDocument(pdfWithPages([[], []]), t)).rejects.toThrow('OCR')
  expect(noteRequest).not.toHaveBeenCalled()
})

const doc: NotePage = {
  id: 'ab1234567890',
  title: 'Lecture',
  content: 'Body',
  blocks: [],
  revision: 0,
  created_at: 1,
  updated_at: 1,
  parent_id: null,
  icon: '',
  cover: '',
  pinned: false,
  archived: false,
}
const file = new File(['Body'], 'Lecture.md')

it('hands creation response, treeView, and post-flush pages to the first render only', async () => {
  vi.mocked(noteRequest).mockResolvedValue(doc)
  const treeView = { collapsed: new Set(['folder-1']), scrollTop: 140 }
  let currentPages = [{ ...doc, id: 'existing-1', title: 'Old title', revision: 1, preview: '' }]
  const importer = renderHook(() =>
    useNoteImport(() => currentPages, vi.fn(), true, () => treeView)
  )
  await act(() =>
    importer.result.current.openFile(file, async () => {
      currentPages = [{ ...currentPages[0], title: 'Flushed title', revision: 2 }]
    })
  )
  expect(importer.result.current.dialog).toBeFalsy()
  expect(push).toHaveBeenCalledWith(expect.stringContaining(doc.id))
  const destination = renderHook(() => useNoteDestination(doc.id))
  expect(destination.result.current).toMatchObject({
    doc,
    treeOpen: true,
    treeView,
    pages: [
      expect.objectContaining({ id: doc.id }),
      expect.objectContaining({ id: 'existing-1', title: 'Flushed title', revision: 2 }),
    ],
  })
  destination.unmount()
  expect(renderHook(() => useNoteDestination(doc.id)).result.current).toBeNull()
})

it('expires unconsumed navigation handoff after TTL and clears it when superseded', () => {
  vi.useFakeTimers()
  try {
    prepareNoteDestination({ doc, pages: [], workspace: '' })
    vi.advanceTimersByTime(NOTE_DESTINATION_TTL_MS + 1)
    expect(renderHook(() => useNoteDestination(doc.id)).result.current).toBeNull()

    prepareNoteDestination({ doc, pages: [], workspace: '' })
    const other = renderHook(() => useNoteDestination('other-doc-id'))
    expect(other.result.current).toBeNull()
    other.unmount()
    expect(renderHook(() => useNoteDestination(doc.id)).result.current).toBeNull()
  } finally {
    vi.useRealTimers()
  }
})

it('shows delayed progress during a pending import and clears it on failure', async () => {
  vi.useFakeTimers()
  try {
    let fail!: (error: Error) => void
    vi.mocked(noteRequest).mockImplementation(
      () =>
        new Promise((_, reject) => {
          fail = reject
        })
    )
    const onError = vi.fn()
    const importer = renderHook(() => useNoteImport([], onError))
    let operation!: Promise<void>
    await act(async () => {
      operation = importer.result.current.openFile(file)
    })
    act(() => vi.advanceTimersByTime(499))
    expect(importer.result.current.dialog).toBeFalsy()
    act(() => vi.advanceTimersByTime(1))
    vi.useRealTimers()
    const modal = render(<>{importer.result.current.dialog}</>)
    expect(await screen.findByRole('dialog')).toHaveTextContent(file.name)
    await act(async () => {
      fail(new Error('Import failed'))
      await operation
      expect(onError).toHaveBeenCalledWith('Import failed')
    })
    modal.rerender(<>{importer.result.current.dialog}</>)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(importer.result.current.importing).toBe(false)
  } finally {
    vi.useRealTimers()
  }
})
