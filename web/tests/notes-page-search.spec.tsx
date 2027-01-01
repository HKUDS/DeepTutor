import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import CoWriterHomePage from '@/app/(shell)/(workspace)/co-writer/page'
import { listNotes, searchNotes, type NoteSummary } from '@/lib/notes-api'

const t = vi.hoisted(
  () => (key: string, values?: Record<string, unknown>) =>
    key.replace(/{{(\w+)}}/g, (_, name) => String(values?.[name]))
)
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t, i18n: { language: 'en' } }) }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/components/learning/create-request', () => ({ useCreateRequest: () => {} }))
vi.mock('@/features/notes/components/NoteReview', () => ({ default: () => null }))
vi.mock('@/features/notes/components/NotePageActions', () => ({ default: () => null }))
vi.mock('@/features/notes/components/useNoteImport', () => ({
  noteDocumentTypes: '',
  useNoteImport: () => ({ openFile: vi.fn(), importing: false, dialog: null }),
}))
vi.mock('@/features/notes/components/useNoteNavigation', () => ({
  useNoteDestination: () => undefined,
}))
vi.mock('@/lib/notes-api', () => ({
  NOTE_QUERY_MAX: 200,
  listNotes: vi.fn(),
  searchNotes: vi.fn(),
  createNote: vi.fn(),
  saveNote: vi.fn(),
}))

const page = (id: string, preview = '', parent_id: string | null = null): NoteSummary => ({
  id,
  title: `Page ${id}`,
  preview,
  parent_id,
  icon: '',
  pinned: false,
  archived: false,
  revision: 1,
  created_at: 1,
  updated_at: 1,
})
const PAGES = [page('one', 'opening words'), page('two'), page('child', '', 'one')]
/** Searches the page has sent, each answered by the test. */
let sent: {
  query: string
  signal: AbortSignal
  answer: (pages: NoteSummary[]) => Promise<void>
  fail: (message: string) => Promise<void>
}[]

beforeEach(async () => {
  sent = []
  vi.mocked(listNotes).mockResolvedValue({ documents: PAGES })
  vi.mocked(searchNotes).mockImplementation(
    (query, signal) =>
      new Promise((resolve, reject) => {
        sent.push({
          query,
          signal: signal!,
          answer: pages => act(async () => resolve({ documents: pages })),
          fail: message => act(async () => reject(new Error(message))),
        })
      })
  )
  render(<CoWriterHomePage />)
  await screen.findByText('Page one')
})
const type = (value: string) =>
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search pages' }), { target: { value } })
const sentCount = (count: number) => waitFor(() => expect(sent).toHaveLength(count))

it('finds a page by text the list does not carry, once the server answers', async () => {
  type('  second red ')
  expect(screen.getByRole('status')).toHaveTextContent('Searching…')
  expect(screen.queryByText(/No pages match/)).toBeNull()
  await sentCount(1)
  expect(sent[0].query).toBe('second red')
  await sent[0].answer([PAGES[2]])
  expect(screen.getByText('Page child')).toBeInTheDocument()
  expect(screen.queryByText('Page two')).toBeNull()
})

it('says nothing matches only after the server has', async () => {
  type('absent')
  await sentCount(1)
  expect(screen.queryByText(/No pages match/)).toBeNull()
  await sent[0].answer([])
  expect(screen.getByText('No pages match “absent”.')).toBeInTheDocument()
})

it('sends one request for a burst of typing and drops an answer that comes late', async () => {
  type('f')
  type('fi')
  type('first')
  await sentCount(1)
  expect(sent[0].query).toBe('first')
  type('second')
  expect(sent[0].signal.aborted).toBe(true)
  await sentCount(2)
  await sent[1].answer([PAGES[1]])
  await sent[0].answer([PAGES[2]])
  expect(screen.getByText('Page two')).toBeInTheDocument()
  expect(screen.queryByText('Page child')).toBeNull()
})

it('returns to the full list when cleared, whatever is still on its way', async () => {
  type('second red')
  await sentCount(1)
  type('')
  expect(sent[0].signal.aborted).toBe(true)
  await sent[0].answer([])
  expect(screen.getByText('Page one')).toBeInTheDocument()
  expect(screen.getByText('Page two')).toBeInTheDocument()
  expect(screen.queryByText('Page child')).toBeNull()
  type('   ')
  expect(screen.getByText('Page two')).toBeInTheDocument()
  expect(sent).toHaveLength(1)
})

it('reports a failed search, keeps the matches it has, and tries again', async () => {
  type('OPENING')
  expect(screen.getByText('Page one')).toBeInTheDocument()
  await sentCount(1)
  await sent[0].fail('Request failed (500)')
  expect(screen.getByRole('alert')).toHaveTextContent('Request failed (500)')
  expect(screen.queryByText(/No pages match/)).toBeNull()
  expect(screen.getByText('Page one')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await sentCount(2)
  await sent[1].answer([PAGES[0], PAGES[1]])
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByText('Page two')).toBeInTheDocument()
})
