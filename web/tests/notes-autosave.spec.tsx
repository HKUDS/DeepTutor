import { useEffect } from 'react'
import { fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import NoteWorkspace from '@/features/notes/components/NoteWorkspace'
import {
  clearNoteDestination,
  useNoteDestination,
} from '@/features/notes/components/useNoteNavigation'
import * as coWriter from '@/lib/co-writer-api'
import {
  getNote,
  listNotes,
  saveNote,
  getSuggestions,
  noteRequest,
  reviewSuggestion,
} from '@/lib/notes-api'
import type { NotePage, NoteSuggestion } from '@/lib/notes-api'
const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => router }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/hooks/useAuthStatus', () => ({
  useAuthStatus: () => ({ statusAvailable: true, loading: false, enabled: false }),
}))
vi.mock('@/lib/notes-api', () => ({
  getNote: vi.fn(),
  listNotes: vi.fn(),
  saveNote: vi.fn(),
  getSuggestions: vi.fn(),
  noteRequest: vi.fn(),
  reviewSuggestion: vi.fn(),
  exportNoteFlashcards: vi.fn(),
}))
const foldTest = vi.hoisted(() => ({
  open: null as { key: string; sessionId: string; blockId: string } | null,
  close: vi.fn(),
  pending: undefined as Promise<never> | undefined,
  failLoad: undefined as (() => void) | undefined,
}))
vi.mock('@/features/notes/model/fold-motion', () => foldTest.pending ??= new Promise<never>((_resolve, reject) => {
  foldTest.failLoad = () => reject(new Error('chunk unavailable'))
}))
// The page's conversations run in the chat runtime; autosave does not.
vi.mock('@/features/notes/components/useNoteThreads', () => ({
  useNoteThreads: () => ({
    threads: [],
    open: foldTest.open,
    bound: false,
    hasMessages: false,
    prefill: null,
    send: vi.fn(),
    openThread: vi.fn(),
    startThread: vi.fn(),
    generateBlock: vi.fn(),
    regenerate: vi.fn(),
    removeThread: vi.fn(),
    close: foldTest.close,
  }),
}))
vi.mock('@/features/notes/components/NoteEditor', () => ({
  default: function MockEditor({
    onReady,
    onChange,
    page,
    suggestions,
    onReview,
    reviewErrors,
  }: {
    onReady: (value: unknown) => void
    onChange: (value: NotePage['blocks']) => void
    page: NotePage
    suggestions: NoteSuggestion[]
    onReview: (suggestion: NoteSuggestion, accept: boolean) => void
    reviewErrors: Record<string, string>
  }) {
    useEffect(() => {
      onReady({ setEditable: vi.fn(), replace: vi.fn() })
    }, [])
    return (
      <div>
        Editor{' '}
        <button
          onClick={() =>
            onChange([{ id: 'edited', type: 'paragraph', props: {}, content: 'New content' }])
          }
        >
          Edit block
        </button>
        <output data-testid="editor-snapshot">{JSON.stringify(page.blocks)}</output>
        {suggestions.map(s => (
          <section key={s.id}>
            <button onClick={() => onReview(s, true)}>Accept {s.id}</button>
            <button onClick={() => onReview(s, false)}>Dismiss {s.id}</button>
            {reviewErrors[s.id] && <p role="alert">{reviewErrors[s.id]}</p>}
          </section>
        ))}
      </div>
    )
  },
}))
const page: NotePage = {
  id: 'abcdef123456',
  title: 'Initial',
  content: 'Body',
  blocks: [{ id: 'a', type: 'paragraph', props: {}, content: 'Body' }],
  parent_id: null,
  icon: '',
  cover: '',
  pinned: false,
  archived: false,
  revision: 1,
  created_at: 1,
  updated_at: 1,
}
beforeEach(() => {
  vi.resetAllMocks()
  clearNoteDestination()
  localStorage.clear()
  vi.mocked(getNote).mockResolvedValue({ ...page })
  vi.mocked(listNotes).mockResolvedValue({ documents: [{ ...page, preview: 'Body' }] })
  vi.mocked(getSuggestions).mockResolvedValue({ suggestions: [] })
  vi.mocked(noteRequest).mockResolvedValue({ pages: [] })
})

const proposal: NoteSuggestion = {
  id: 's1',
  operation: 'replace',
  block_id: 'a',
  markdown: '',
  explanation: '',
  original: page.blocks![0],
  blocks: [{ ...page.blocks![0], content: 'Accepted' }],
  status: 'pending',
}
it('flushes a newly typed edit before approval and retains the returned content on remount', async () => {
  let finish!: (value: NotePage) => void
  vi.mocked(getSuggestions).mockResolvedValue({ suggestions: [proposal] })
  vi.mocked(saveNote).mockImplementationOnce(
    () =>
      new Promise(resolve => {
        finish = resolve
      })
  )
  const accepted = {
    ...page,
    blocks: [
      ...proposal.blocks!,
      { id: 'edited', type: 'paragraph', props: {}, content: 'New content' },
    ],
    revision: 3,
  }
  vi.mocked(reviewSuggestion).mockResolvedValue(accepted)
  const ui = render(<NoteWorkspace docId={page.id} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit block' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Accept s1' }))
  await waitFor(() => expect(saveNote).toHaveBeenCalledTimes(1))
  expect(reviewSuggestion).not.toHaveBeenCalled()
  finish({ ...page, revision: 2 })
  await waitFor(() =>
    expect(reviewSuggestion).toHaveBeenCalledWith(page.id, 's1', true, proposal.blocks)
  )
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('Accepted')
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('New content')
  ui.unmount()
  vi.mocked(getNote).mockResolvedValue(accepted)
  vi.mocked(getSuggestions).mockResolvedValue({ suggestions: [] })
  render(<NoteWorkspace docId={page.id} />)
  expect(await screen.findByTestId('editor-snapshot')).toHaveTextContent('Accepted')
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('New content')
})
it('keeps conflicting edits intact and lets the user dismiss the suggestion locally', async () => {
  vi.mocked(getSuggestions).mockResolvedValue({ suggestions: [proposal] })
  vi.mocked(reviewSuggestion)
    .mockRejectedValueOnce(
      new Error('The suggested block changed. Ask Dito to revise the suggestion.')
    )
    .mockResolvedValueOnce(page)
  render(<NoteWorkspace docId={page.id} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Accept s1' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Your edits are safe')
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('Body')
  vi.mocked(getSuggestions).mockResolvedValue({ suggestions: [] })
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss s1' }))
  await waitFor(() =>
    expect(screen.queryByRole('button', { name: 'Accept s1' })).not.toBeInTheDocument()
  )
  expect(reviewSuggestion).toHaveBeenLastCalledWith(page.id, 's1', false, undefined)
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('Body')
})
it('passes current blocks back to the editor so remounts cannot restore stale content', async () => {
  vi.mocked(saveNote).mockResolvedValue({ ...page, revision: 2 })
  render(<NoteWorkspace docId={page.id} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit block' }))
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('New content')
  await waitFor(() => expect(saveNote).toHaveBeenCalledTimes(1), { timeout: 3000 })
  expect(vi.mocked(saveNote).mock.calls[0][1].blocks?.[0].id).toBe('edited')
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('New content')
})
it('serializes edits made during an in-flight save against the returned revision', async () => {
  let finish!: (value: NotePage) => void
  vi.mocked(saveNote)
    .mockImplementationOnce(
      () =>
        new Promise(resolve => {
          finish = resolve
        })
    )
    .mockResolvedValueOnce({ ...page, title: 'Second', revision: 3 })
  render(<NoteWorkspace docId={page.id} />)
  const title = await screen.findByRole('textbox', { name: 'Page title' })
  fireEvent.change(title, { target: { value: 'First' } })
  await waitFor(() => expect(saveNote).toHaveBeenCalledTimes(1), { timeout: 3000 })
  fireEvent.change(title, { target: { value: 'Second' } })
  finish({ ...page, title: 'First', revision: 2 })
  await waitFor(() => expect(saveNote).toHaveBeenCalledTimes(2))
  expect(vi.mocked(saveNote).mock.calls[1][1]).toMatchObject({
    title: 'Second',
    expected_revision: 2,
  })
  await waitFor(() => expect(screen.getByText('Saved')).toBeInTheDocument())
  expect(title).toHaveValue('Second')
})
it('keeps a recovery draft on conflict instead of overwriting a newer page', async () => {
  vi.mocked(saveNote).mockRejectedValue(new Error('This page changed elsewhere'))
  render(<NoteWorkspace docId={page.id} />)
  fireEvent.change(await screen.findByRole('textbox', { name: 'Page title' }), {
    target: { value: 'Unsaved' },
  })
  await waitFor(
    () => expect(screen.getByRole('alert')).toHaveTextContent('This page changed elsewhere'),
    { timeout: 3000 }
  )
  expect(localStorage.getItem(`deeptutor.notes.draft:local:${page.id}`)).toContain('Unsaved')
})


it('keeps a new thread open when the old fold chunk fails, and can close the current thread', async () => {
  const Companion = ({onClose}: {onClose: () => void}) => <button onClick={onClose}>Fold thread</button>
  const thread = (id: string) => ({ key: id, sessionId: id, blockId: 'a' })
  foldTest.open = thread('first')
  try {
    const view = render(<NoteWorkspace docId={page.id} companion={Companion} />)
    fireEvent.click(await screen.findByRole('button', {name: 'Fold thread'}))
    await waitFor(() => expect(foldTest.failLoad).toBeTypeOf('function'))
    foldTest.open = thread('second')
    view.rerender(<NoteWorkspace docId={page.id} companion={Companion} />)
    foldTest.failLoad!()
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(foldTest.close).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', {name: 'Fold thread'}))
    await waitFor(() => expect(foldTest.close).toHaveBeenCalledTimes(1))
  } finally {
    foldTest.open = null
  }
})

it('deletes the selected child while preserving unsaved edits on its same-named parent', async () => {
  const parent = { ...page, preview: 'Body' }
  const child = { ...parent, parent_id: parent.id, id: '123456abcdef' }
  vi.mocked(listNotes)
    .mockResolvedValueOnce({ documents: [parent, child] })
    .mockResolvedValue({ documents: [parent] })
  vi.mocked(saveNote).mockResolvedValue({ ...page, revision: 2 })
  const remove = vi.spyOn(coWriter, 'deleteCoWriterDocument').mockResolvedValue(true)
  render(<NoteWorkspace docId={parent.id} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit block' }))
  fireEvent.click(screen.getByRole('button', { name: 'Page tree' }))
  const row = (await screen.findAllByRole('link', { name: parent.title }))
    .find(link => link.getAttribute('href') === `/co-writer/${child.id}`)!
  fireEvent.contextMenu(row)
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete page' }))
  await waitFor(() => expect(remove).toHaveBeenCalledWith(child.id))
  expect(saveNote).toHaveBeenCalledWith(parent.id, expect.objectContaining({ expected_revision: 1 }))
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('New content')
  expect(router.replace).not.toHaveBeenCalled()
  expect(router.push).not.toHaveBeenCalled()
})

it('reloads server-confirmed child state when deleting its parent page', async () => {
  const parent = { ...page, id: 'parent123456', title: 'Parent', preview: '' }
  const child: NotePage = {
    ...page,
    id: 'child1234567',
    title: 'Child',
    parent_id: parent.id,
    revision: 1,
  }
  const serverChild: NotePage = {
    ...child,
    parent_id: null,
    content: 'Updated elsewhere',
    blocks: [{ id: 'srv', type: 'paragraph', props: {}, content: 'Updated elsewhere' }],
    revision: 4,
  }
  vi.mocked(getNote)
    .mockResolvedValueOnce(child)
    .mockResolvedValueOnce(serverChild)
  vi.mocked(listNotes)
    .mockResolvedValueOnce({ documents: [parent, { ...child, preview: '' }] })
    .mockResolvedValue({ documents: [{ ...serverChild, preview: '' }] })
  const remove = vi.spyOn(coWriter, 'deleteCoWriterDocument').mockResolvedValue(true)
  render(<NoteWorkspace docId={child.id} />)
  await screen.findByTestId('editor-snapshot')
  fireEvent.click(screen.getByRole('button', { name: 'Page tree' }))
  const tree = await waitFor(() => {
    const el = document.getElementById('note-page-tree')
    expect(el).not.toBeNull()
    return el!
  })
  const parentLink = await within(tree).findByRole('link', { name: 'Parent' })
  fireEvent.contextMenu(parentLink)
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete page' }))
  await waitFor(() => expect(remove).toHaveBeenCalledWith(parent.id))
  await waitFor(() =>
    expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('Updated elsewhere')
  )
})

it('notifies embedded hosts when the current note returns 404 or is deleted', async () => {
  const onPageRemoved = vi.fn()
  vi.mocked(getNote).mockRejectedValueOnce(Object.assign(new Error('Document not found'), { status: 404 }))
  const first = render(<NoteWorkspace docId={page.id} embedded onPageRemoved={onPageRemoved} />)
  await waitFor(() => expect(onPageRemoved).toHaveBeenCalledWith(page.id))
  first.unmount()

  onPageRemoved.mockClear()
  vi.mocked(getNote).mockResolvedValueOnce({ ...page })
  const remove = vi.spyOn(coWriter, 'deleteCoWriterDocument').mockResolvedValue(true)
  render(<NoteWorkspace docId={page.id} embedded onPageRemoved={onPageRemoved} />)
  await screen.findByTestId('editor-snapshot')
  fireEvent.click(screen.getByRole('button', { name: 'More page actions' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete current page' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete page' }))
  await waitFor(() => expect(remove).toHaveBeenCalledWith(page.id))
  await waitFor(() => expect(onPageRemoved).toHaveBeenCalledWith(page.id))
})

it('passes the post-flush pages snapshot when switching pages after a title edit', async () => {
  const other: NotePage = {
    ...page,
    id: 'other1234567',
    title: 'Other page',
    revision: 1,
  }
  vi.mocked(getNote).mockImplementation(async id => (id === other.id ? other : { ...page }))
  vi.mocked(listNotes).mockResolvedValue({
    documents: [
      { ...page, preview: 'Body' },
      { ...other, preview: 'Other' },
    ],
  })
  vi.mocked(saveNote).mockResolvedValue({ ...page, title: 'Renamed', revision: 2 })
  render(<NoteWorkspace docId={page.id} />)
  const titleInput = await screen.findByRole('textbox', { name: 'Page title' })
  fireEvent.change(titleInput, { target: { value: 'Renamed' } })
  fireEvent.click(screen.getByRole('button', { name: 'Page tree' }))
  fireEvent.click(await screen.findByRole('link', { name: 'Other page' }))
  await waitFor(() =>
    expect(router.push).toHaveBeenCalledWith(expect.stringContaining(`/co-writer/${other.id}`), {
      scroll: false,
    })
  )
  const handoff = renderHook(() => useNoteDestination(other.id))
  expect(handoff.result.current?.pages).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ id: page.id, title: 'Renamed', revision: 2 }),
    ])
  )
})

it('pins a promoted child with its server-confirmed revision while the destination page list is still pending', async () => {
  const grandparent: NotePage = { ...page, id: 'grandparent1', title: 'Grandparent', parent_id: null, revision: 1 }
  const parent: NotePage = { ...page, id: 'parent123456', title: 'Parent', parent_id: grandparent.id, revision: 1 }
  const child: NotePage = { ...page, id: 'child1234567', title: 'Child', parent_id: parent.id, revision: 1 }
  const promotedChild: NotePage = { ...child, parent_id: grandparent.id, revision: 2 }
  const pinnedChild: NotePage = { ...promotedChild, pinned: true, revision: 3 }

  let resolveDestinationList!: (value: { documents: (NotePage & { preview: string })[] }) => void
  vi.mocked(getNote).mockImplementation(async id =>
    id === grandparent.id ? { ...grandparent } : { ...parent }
  )
  vi.mocked(listNotes)
    // Initial tree load on Parent
    .mockResolvedValueOnce({
      documents: [
        { ...grandparent, preview: '' },
        { ...parent, preview: '' },
        { ...child, preview: '' },
      ],
    })
    // Server-confirmed summaries fetched during loadDestination after deleting Parent
    .mockResolvedValueOnce({
      documents: [
        { ...grandparent, preview: '' },
        { ...promotedChild, preview: '' },
      ],
    })
    // Delayed background listNotes() on destination Grandparent mount
    .mockImplementationOnce(
      () =>
        new Promise(resolve => {
          resolveDestinationList = resolve
        })
    )
  const remove = vi.spyOn(coWriter, 'deleteCoWriterDocument').mockResolvedValue(true)
  vi.mocked(saveNote).mockResolvedValue(pinnedChild)

  const parentView = render(<NoteWorkspace docId={parent.id} />)
  await screen.findByTestId('editor-snapshot')
  fireEvent.click(screen.getByRole('button', { name: 'Page tree' }))
  await screen.findByRole('link', { name: 'Child' })

  fireEvent.click(screen.getByRole('button', { name: 'More page actions' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete current page' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete page' }))

  await waitFor(() => expect(remove).toHaveBeenCalledWith(parent.id))
  await waitFor(() =>
    expect(router.replace).toHaveBeenCalledWith(expect.stringContaining(`/co-writer/${grandparent.id}`), {
      scroll: false,
    })
  )
  parentView.unmount()

  render(<NoteWorkspace docId={grandparent.id} />)
  const promotedLink = await screen.findByRole('link', { name: 'Child' })
  fireEvent.contextMenu(promotedLink)
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Pin to top' }))

  await waitFor(() =>
    expect(saveNote).toHaveBeenCalledWith(child.id, {
      pinned: true,
      expected_revision: 2,
    })
  )
  resolveDestinationList({
    documents: [
      { ...grandparent, preview: '' },
      { ...pinnedChild, preview: '' },
    ],
  })
})

it('says loading until the page is on screen, and never saved for a page that failed to load', async () => {
  let finish!: (value: NotePage) => void
  vi.mocked(getNote).mockImplementationOnce(() => new Promise(resolve => (finish = resolve)))
  const ui = render(<NoteWorkspace docId={page.id} />)
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  expect(screen.queryByText('Saved')).not.toBeInTheDocument()
  finish({ ...page })
  expect(await screen.findByText('Saved', {}, { timeout: 4000 })).toBeInTheDocument()
  expect(screen.getByTestId('editor-snapshot')).toHaveTextContent('Body')
  ui.unmount()

  vi.mocked(getNote).mockRejectedValueOnce(new Error('offline'))
  render(<NoteWorkspace docId={page.id} />)
  expect(await screen.findByText('Load failed', {}, { timeout: 4000 })).toBeInTheDocument()
  expect(screen.queryByText('Saved')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Reload page' })).toBeInTheDocument()
  expect(saveNote).not.toHaveBeenCalled()
})
