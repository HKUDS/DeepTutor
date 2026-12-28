/** Getting into and out of the new-book form, and what a finished request does. */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const nav = vi.hoisted(() => ({
  query: '',
  replace: vi.fn(),
  create: vi.fn(),
  notify: vi.fn(),
  library: vi.fn(),
  auth: vi.fn(),
  t: (key: string) => key,
}))
const router = { push: vi.fn(), replace: nav.replace }

vi.mock('next/navigation', () => ({
  useParams: () => ({}),
  usePathname: () => '/learning/books',
  useSearchParams: () => new URLSearchParams(nav.query),
  useRouter: () => router,
}))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: nav.t }) }))
vi.mock('@/lib/notifications', () => ({ notify: nav.notify }))
vi.mock('@/lib/learning-library', () => ({ learningLibrary: nav.library }))
vi.mock('@/lib/auth', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/auth')>()),
  fetchAuthStatus: nav.auth,
}))
vi.mock('@/lib/use-book-stream', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/use-book-stream')>()),
  useBookStream: vi.fn(),
}))
vi.mock('@/lib/book-api', () => ({
  BookApiError: class BookApiError extends Error {},
  bookApi: { create: nav.create },
}))
vi.mock('@/app/(shell)/(workspace)/learning/books/components/BookLibrary', () => ({
  default: ({ onNewBook }: { onNewBook: () => void }) => (
    <button onClick={onNewBook}>New book</button>
  ),
}))
vi.mock('@/app/(shell)/(workspace)/learning/books/components/BookCreator', () => ({
  default: ({ back, onCancel, onCreate, failure, loading }: any) => (
    <div data-testid="creator">
      {back}
      <button onClick={onCancel}>Cancel</button>
      <input aria-label="draft" />
      {loading && <p role="status">Generating</p>}
      <button onClick={() => onCreate({ user_intent: 'Probability' })}>Generate</button>
      {failure && <p role="alert">{failure.error.message}</p>}
    </div>
  ),
}))
vi.mock('@/app/(shell)/(workspace)/learning/books/components/BookGenerationActivity', () => ({
  default: () => null,
}))
vi.mock('@/app/(shell)/(workspace)/learning/books/components/PageReader', () => ({ default: () => null }))
vi.mock('@/app/(shell)/(workspace)/learning/books/components/BookChatPanel', () => ({ default: () => null }))
vi.mock('@/app/(shell)/(workspace)/learning/books/components/SpineEditor', () => ({ default: () => null }))

import BookPage from '@/app/(shell)/(workspace)/learning/books/BooksRoute'
import { bookDraftScope, readBookDraft, writeBookDraft } from '@/lib/book-draft'
import { BookSocketOutcomeUnknownError } from '@/lib/book-ws-operation'
import { setCoveredPath } from '@/lib/page-cover'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'
import { rememberWorkspaceId } from '@/lib/workspace-scope'

const saveDraft = (intent: string) =>
  writeBookDraft(bookDraftScope()!, { intent, language: 'auto', depth: 'standard', sources: [] })
const savedIntent = () => readBookDraft(bookDraftScope()!)?.intent

const signIn = (user_id: string) =>
  updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id })

/** Runs something and lets everything it set off finish inside `act`. */
const settled = (run: () => unknown = () => undefined) =>
  act(async () => {
    run()
    await new Promise(resolve => setTimeout(resolve))
  })
async function openPage() {
  const view = render(<BookPage />)
  await settled()
  return view
}
const generate = () => settled(() => fireEvent.click(screen.getByText('Generate')))

// The page logs a failed request on purpose. Each test says which failures it
// causes; any other error, React's warnings included, fails the test.
let causedFailures: string[] = []
let loggedFailures: string[] = []
let otherErrors: string[] = []

/** A create request the test settles itself. */
function pendingCreate() {
  let finish!: (id: string) => Promise<void>
  let fail!: (reason: string | Error) => Promise<void>
  nav.create.mockReturnValueOnce(
    new Promise((resolve, reject) => {
      finish = id => settled(() => resolve({ book: { id }, proposal: {} }))
      fail = reason => {
        const error = typeof reason === 'string' ? new Error(reason) : reason
        causedFailures.push(error.message)
        return settled(() => reject(error))
      }
    })
  )
  return { finish, fail }
}

// Requests are tracked for the life of the tab, so each test is a new reader.
let reader = ''
let readers = 0

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  nav.query = ''
  for (const mock of [nav.replace, nav.create, nav.notify, nav.library, nav.auth]) mock.mockReset()
  nav.library.mockResolvedValue({ items: [], can_create: true })
  reader = `reader-${++readers}`
  signIn(reader)
  vi.spyOn(window.history, 'pushState').mockImplementation(() => undefined)
  vi.spyOn(window.history, 'replaceState').mockImplementation(() => undefined)
  vi.spyOn(window.history, 'back').mockImplementation(() => undefined)
  causedFailures = []
  loggedFailures = []
  otherErrors = []
  // The shared setup's handler, which throws on React's act warnings.
  const strict = vi.mocked(console.error).getMockImplementation()!
  vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
    if (args[0] === 'Generate proposal failed:' && args[1] instanceof Error) {
      loggedFailures.push(args[1].message)
      return
    }
    otherErrors.push(args.map(String).join(' '))
    strict(...args)
  })
})
afterEach(async () => {
  // Unmount first: signing out under a mounted page is an update of its own.
  cleanup()
  await settled()
  updateRecoveryPrincipal(null)
  expect(otherErrors).toEqual([])
  expect(loggedFailures).toEqual(causedFailures)
})

/** Renders the library, opens the form from it, and follows the URL. */
async function openForm() {
  const view = await openPage()
  fireEvent.click(await screen.findByText('New book'))
  expect(window.history.pushState).toHaveBeenCalledWith(
    null, '', expect.stringMatching(/^\/learning\/books\?create=1/)
  )
  const visit = (query: string) => {
    nav.query = query
    view.rerender(<BookPage />)
  }
  visit('create=1')
  expect(screen.getByTestId('creator')).toBeInTheDocument()
  return { ...view, visit }
}

it('gives the form its own history entry, so one Back shows the library', async () => {
  const { visit } = await openForm()
  visit('')
  expect(screen.queryByTestId('creator')).toBeNull()
  expect(screen.getByText('New book')).toBeInTheDocument()
})

it.each(['All books', 'Cancel'])('"%s" steps back to the library it came from', async label => {
  await openForm()
  fireEvent.click(screen.getByText(label))
  expect(window.history.back).toHaveBeenCalledOnce()
  expect(window.history.pushState).toHaveBeenCalledOnce()
})

it('goes to the library, not off the page, when the form was opened by link', async () => {
  nav.query = 'create=1'
  await openPage()
  fireEvent.click(screen.getByText('All books'))
  expect(window.history.back).not.toHaveBeenCalled()
  expect(window.history.replaceState).toHaveBeenCalledWith(null, '', '/learning/books')
})

it('replaces the form with the finished proposal and drops the draft', async () => {
  saveDraft('Probability')
  nav.create.mockResolvedValue({ book: { id: 'bk-1' }, proposal: {} })
  await openForm()
  await generate()
  await waitFor(() =>
    expect(nav.replace).toHaveBeenCalledWith('/learning/books/bk-1')
  )
  expect(savedIntent()).toBeUndefined()
})

it('keeps the form and the draft when the request fails, and clears the error on retry', async () => {
  saveDraft('Probability')
  nav.create.mockRejectedValueOnce(new Error('HTTP 400'))
  causedFailures.push('HTTP 400')
  await openForm()
  await generate()
  expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 400')
  expect(savedIntent()).toBe('Probability')
  expect(nav.replace).not.toHaveBeenCalled()

  nav.create.mockReturnValue(new Promise(() => undefined))
  await generate()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('does not pull the reader back when a proposal finishes after they left', async () => {
  saveDraft('Probability')
  let finish!: (value: unknown) => void
  nav.create.mockReturnValue(new Promise(resolve => { finish = resolve }))
  const { visit } = await openForm()
  await generate()
  visit('')
  saveDraft('A newer idea')
  await settled(() => finish({ book: { id: 'bk-1' }, proposal: {} }))
  await waitFor(() =>
    expect(nav.notify).toHaveBeenCalledWith(
      'Your book proposal is ready. Open it from the Books page.',
      expect.objectContaining({ tone: 'success' })
    )
  )
  expect(nav.replace).not.toHaveBeenCalled()
  expect(savedIntent()).toBe('A newer idea')
})

/** Submits, leaves Books altogether, and opens the form again. */
async function submitLeaveAndReturn() {
  await openForm()
  await generate()
  cleanup()
  nav.query = 'create=1'
  return openPage()
}

it('shows a reopened form that its request is running, and does not send it twice', async () => {
  saveDraft('Probability')
  const request = pendingCreate()
  await submitLeaveAndReturn()
  expect(screen.getByRole('status')).toHaveTextContent('Generating')
  await generate()
  expect(nav.create).toHaveBeenCalledOnce()

  // The reopened form follows the request to its book, and lets go of the text.
  fireEvent.change(screen.getByLabelText('draft'), { target: { value: 'Probability' } })
  await request.finish('bk-1')
  await waitFor(() => expect(nav.replace).toHaveBeenCalledWith('/learning/books/bk-1'))
  expect(nav.replace).toHaveBeenCalledOnce()
  expect(nav.notify).not.toHaveBeenCalled()
  expect(screen.queryByRole('status')).toBeNull()
  expect(screen.getByLabelText('draft')).toHaveValue('')
  expect(savedIntent()).toBeUndefined()
})

it('releases a reopened form when the request fails, and says why', async () => {
  saveDraft('Probability')
  const request = pendingCreate()
  await submitLeaveAndReturn()
  await request.fail('HTTP 400')
  expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 400')
  expect(screen.queryByRole('status')).toBeNull()
  expect(savedIntent()).toBe('Probability')
  pendingCreate()
  await generate()
  expect(nav.create).toHaveBeenCalledTimes(2)
})

it('reports a failure to a reader who is elsewhere, and still shows it on return', async () => {
  const request = pendingCreate()
  await openForm()
  await generate()
  cleanup()
  await request.fail('HTTP 400')
  await waitFor(() => expect(nav.notify).toHaveBeenCalledOnce())
  expect(nav.notify.mock.calls[0][1]).toMatchObject({ tone: 'error' })

  nav.query = 'create=1'
  await openPage()
  expect(screen.getByRole('alert')).toHaveTextContent('HTTP 400')
  expect(screen.queryByRole('status')).toBeNull()
})

it('lists the new book in a library opened while it was being proposed', async () => {
  const request = pendingCreate()
  const view = await submitLeaveAndReturn()
  nav.query = ''
  view.rerender(<BookPage />)
  await waitFor(() => expect(nav.library).toHaveBeenCalled())
  nav.library.mockClear()
  await request.finish('bk-1')
  await waitFor(() => expect(nav.library).toHaveBeenCalled())
  expect(nav.replace).not.toHaveBeenCalled()
})

it.each([
  ['account', () => signIn(`${reader}-other`), () => signIn(reader)],
  ['workspace', () => rememberWorkspaceId('w2'), () => rememberWorkspaceId('')],
])('keeps a request to the %s that sent it', async (_name, leave, comeBack) => {
  saveDraft('Theirs')
  const theirs = pendingCreate()
  await openForm()
  await generate()
  cleanup()

  act(leave)
  saveDraft('Mine')
  const mine = pendingCreate()
  await openPage()
  expect(screen.queryByRole('status')).toBeNull()
  await generate()
  expect(nav.create).toHaveBeenCalledTimes(2)

  // The first outcome neither reaches this reader nor releases their request.
  await theirs.fail('HTTP 400 private')
  expect(nav.notify).not.toHaveBeenCalled()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByRole('status')).toBeInTheDocument()
  await mine.finish('bk-2')
  await waitFor(() => expect(nav.replace).toHaveBeenCalledOnce())
  // What was sent said "Probability", so this draft is not the one it used up.
  expect(savedIntent()).toBe('Mine')
  cleanup()

  act(comeBack)
  await openPage()
  expect(screen.getByRole('alert')).toHaveTextContent('HTTP 400 private')
  expect(savedIntent()).toBe('Theirs')
})

it.each([
  ['account', () => signIn(`${reader}-other`), () => signIn(reader)],
  ['workspace', () => rememberWorkspaceId('w2'), () => rememberWorkspaceId('')],
])('clears a finished draft only in the %s that sent it', async (_name, leave, comeBack) => {
  saveDraft('Probability')
  const request = pendingCreate()
  await openForm()
  await generate()
  cleanup()

  // The very same text elsewhere is still a different draft.
  act(leave)
  saveDraft('Probability')
  nav.query = 'create=1'
  await openPage()
  fireEvent.change(screen.getByLabelText('draft'), { target: { value: 'Being typed' } })
  await request.finish('bk-1')
  expect(savedIntent()).toBe('Probability')
  expect(screen.getByLabelText('draft')).toHaveValue('Being typed')
  expect(screen.queryByRole('status')).toBeNull()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(nav.replace).not.toHaveBeenCalled()
  expect(nav.notify).not.toHaveBeenCalled()
  cleanup()

  act(comeBack)
  expect(savedIntent()).toBeUndefined()
  await openPage()
  expect(screen.queryByRole('status')).toBeNull()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('switches state with the account even when the page stays mounted', async () => {
  const request = pendingCreate()
  await openForm()
  await generate()
  expect(screen.getByRole('status')).toBeInTheDocument()
  act(() => signIn(`${reader}-other`))
  expect(screen.queryByRole('status')).toBeNull()
  await request.finish('bk-1')
  expect(nav.replace).not.toHaveBeenCalled()
  expect(nav.notify).not.toHaveBeenCalled()
})

it('waits for a session that is being re-checked before reporting the outcome', async () => {
  const request = pendingCreate()
  await openForm()
  await generate()
  act(() => updateRecoveryPrincipal(null))
  nav.auth.mockImplementation(async () => signIn(reader))
  await request.finish('bk-1')
  await waitFor(() => expect(nav.replace).toHaveBeenCalledWith('/learning/books/bk-1'))
})

it('empties the form under Settings, so closing it cannot send the same text again', async () => {
  const request = pendingCreate()
  await openForm()
  await generate()
  fireEvent.change(screen.getByLabelText('draft'), { target: { value: 'Probability' } })
  setCoveredPath('/learning/books')
  try {
    await request.finish('bk-1')
    await waitFor(() => expect(nav.notify).toHaveBeenCalledOnce())
    expect(nav.replace).not.toHaveBeenCalled()
    expect(screen.getByLabelText('draft')).toHaveValue('')
  } finally {
    setCoveredPath(null)
  }
})

const NO_ANSWER = 'Book WebSocket closed before create_result was received'

it('calls a request without an answer unknown, and never sends it again by itself', async () => {
  saveDraft('Probability')
  const request = pendingCreate()
  await openForm()
  await generate()
  cleanup()
  await request.fail(new BookSocketOutcomeUnknownError(NO_ANSWER))
  await waitFor(() => expect(nav.notify).toHaveBeenCalledOnce())
  expect(nav.notify).toHaveBeenCalledWith(
    'Your book proposal may still be generating. Check the books in this workspace before sending it again.',
    expect.objectContaining({ tone: 'info' })
  )

  nav.query = 'create=1'
  await openPage()
  expect(screen.getByRole('alert')).toHaveTextContent(NO_ANSWER)
  expect(savedIntent()).toBe('Probability')
  expect(nav.create).toHaveBeenCalledOnce()
  // Not locked either: the reader may decide to send it again.
  expect(screen.queryByRole('status')).toBeNull()
  pendingCreate()
  await generate()
  expect(nav.create).toHaveBeenCalledTimes(2)
})

it('looks for the book again when the library opens after an unknown outcome', async () => {
  const request = pendingCreate()
  const { visit } = await openForm()
  await generate()
  await request.fail(new BookSocketOutcomeUnknownError(NO_ANSWER))
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  nav.library.mockClear()
  visit('')
  await waitFor(() => expect(nav.library).toHaveBeenCalledOnce())
})

it.each([
  ['account', () => signIn(`${reader}-other`), () => signIn(reader)],
  ['workspace', () => rememberWorkspaceId('w2'), () => rememberWorkspaceId('')],
])('shows an unknown outcome only in the %s that sent it', async (_name, leave, comeBack) => {
  saveDraft('Theirs')
  const request = pendingCreate()
  await openForm()
  await generate()
  cleanup()
  act(leave)
  nav.query = 'create=1'
  await openPage()
  await request.fail(new BookSocketOutcomeUnknownError(NO_ANSWER))
  expect(nav.notify).not.toHaveBeenCalled()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(savedIntent()).toBeUndefined()
  cleanup()

  act(comeBack)
  await openPage()
  expect(screen.getByRole('alert')).toHaveTextContent(NO_ANSWER)
  expect(savedIntent()).toBe('Theirs')
})
