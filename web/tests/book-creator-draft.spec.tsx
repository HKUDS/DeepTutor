/** The new-book form: failures, retry, saved drafts and the keyboard. */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import BookCreator from '@/app/(shell)/(workspace)/learning/books/components/BookCreator'
import { BookApiError } from '@/lib/book-api'
import { bookDraftScope, readBookDraft, writeBookDraft } from '@/lib/book-draft'
import type { Book, BookProposal } from '@/lib/book-types'
import { BookSocketOutcomeUnknownError } from '@/lib/book-ws-operation'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'
import { rememberWorkspaceId } from '@/lib/workspace-scope'
import { browserStorage } from '@/shared/storage'

const RAW =
  "[deeptutor] Error: HTTP 400: {'message': 'Invalid request body or parameters.', 'code': 'invalid_request'}"

const sources = vi.hoisted(() => ({
  candidates: [] as Array<Record<string, unknown>>,
  hydrate: vi.fn(),
}))

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({ language: 'en' }) }))
vi.mock('@/hooks/useTopicSourceLibrary', async importOriginal => ({
  toggleSourceSelection: (
    await importOriginal<typeof import('@/hooks/useTopicSourceLibrary')>()
  ).toggleSourceSelection,
  catalogTranslate: () => (key: string) => key,
  useTopicSourceLibrary: () => ({
    library: {},
    loading: false,
    candidates: sources.candidates,
    childLists: {},
    loadChildren: vi.fn(),
  }),
  hydrateTopicSource: sources.hydrate,
}))
vi.mock('@/components/space/learning/TopicWizardSteps', () => ({
  SourcesStep: ({ selected, onToggle }: { selected: Set<string>; onToggle: (k: string) => void }) => (
    <button type="button" onClick={() => onToggle('file-1')}>{`sources ${selected.size}`}</button>
  ),
}))
vi.mock('@/shared/ui/Tooltip', () => ({
  default: ({ children }: { children: React.ReactNode }) => children,
}))

const signIn = (user_id: string) =>
  updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id })
const intentField = () => screen.getByRole('textbox', { name: 'Learning intent' })
const type = (value: string) => fireEvent.change(intentField(), { target: { value } })

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  rememberWorkspaceId('')
  sources.candidates = []
  sources.hydrate.mockReset().mockImplementation(async (row: { sourceId: string }) => ({
    source_id: row.sourceId,
  }))
  signIn('ann')
})
afterEach(async () => {
  // Unmount first: signing out under a mounted form is an update of its own.
  cleanup()
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve))
  })
  updateRecoveryPrincipal(null)
})

it('explains a failure in plain words, keeps the raw error, and retries the same input', async () => {
  const onCreate = vi.fn()
  const { rerender } = render(<BookCreator onCreate={onCreate} />)
  type('Probability')
  rerender(
    <BookCreator onCreate={onCreate} failure={{ step: 'create', error: new Error(RAW) }} />
  )

  const alert = screen.getByRole('alert')
  expect(alert).toHaveTextContent('Could not generate the proposal')
  expect(alert).toHaveTextContent('The model service did not accept the request.')
  expect(screen.getByText(RAW).closest('details')).not.toHaveAttribute('open')
  expect(screen.getByRole('link', { name: 'Open model settings' })).toHaveAttribute(
    'href',
    '/settings/llm'
  )
  expect(intentField()).toHaveValue('Probability')

  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await waitFor(() => expect(onCreate).toHaveBeenCalledOnce())
  expect(onCreate.mock.calls[0][0]).toMatchObject({
    user_intent: 'Probability',
    language: 'auto',
    depth: 'standard',
    source_refs: [],
  })
})

it('takes focus on failure only when the reader is not in a field', () => {
  const failed = (error: Error) => (
    <BookCreator onCreate={vi.fn()} failure={{ step: 'create', error }} />
  )
  const { rerender } = render(failed(new Error(RAW)))
  expect(document.activeElement).toContainElement(screen.getByRole('alert'))
  intentField().focus()
  rerender(failed(new Error('another')))
  expect(intentField()).toHaveFocus()
})

it('uses the known wording for a coded server error', () => {
  const error = new BookApiError('book api: 409', 409, 'book_revision_conflict')
  render(<BookCreator onCreate={vi.fn()} failure={{ step: 'confirm', error }} />)
  expect(screen.getByRole('alert')).toHaveTextContent('This book changed while you were working')
  expect(screen.queryByRole('link', { name: 'Open model settings' })).toBeNull()
})

it('restores the whole draft, and a source that is no longer listed still travels', async () => {
  sources.candidates = [{ key: 'file-1', kind: 'file', sourceId: 'notes.pdf', label: 'notes.pdf' }]
  const first = render(<BookCreator onCreate={vi.fn()} />)
  type('Probability')
  fireEvent.click(screen.getByRole('button', { name: 'Deep' }))
  fireEvent.click(screen.getByText('sources 0'))
  expect(screen.getByText('Draft saved')).toBeInTheDocument()
  first.unmount()

  sources.candidates = []
  const onCreate = vi.fn()
  render(<BookCreator onCreate={onCreate} />)
  expect(screen.getByText('Draft restored')).toBeInTheDocument()
  expect(intentField()).toHaveValue('Probability')
  expect(screen.getByText('sources 1')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Generate proposal' }))
  await waitFor(() => expect(onCreate).toHaveBeenCalledOnce())
  expect(onCreate.mock.calls[0][0]).toMatchObject({
    depth: 'deep',
    source_refs: [{ source_id: 'notes.pdf' }],
  })
})

it('asks before discarding a restored draft', () => {
  writeBookDraft(bookDraftScope()!, {
    intent: 'Probability', language: 'auto', depth: 'standard', sources: [],
  })
  render(<BookCreator onCreate={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Start over' }))
  fireEvent.keyDown(window, { key: 'Escape' })
  expect(intentField()).toHaveValue('Probability')
  fireEvent.click(screen.getByRole('button', { name: 'Start over' }))
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
  expect(intentField()).toHaveValue('')
  expect(readBookDraft(bookDraftScope()!)).toBeNull()
})

it('never shows one account the draft of another', () => {
  const first = render(<BookCreator onCreate={vi.fn()} />)
  type('Private to Ann')
  first.unmount()
  signIn('bob')
  render(<BookCreator onCreate={vi.fn()} />)
  expect(intentField()).toHaveValue('')
})

it('says so when the browser cannot keep the draft', () => {
  vi.spyOn(browserStorage, 'write').mockReturnValue(false)
  render(<BookCreator onCreate={vi.fn()} />)
  type('Probability')
  expect(screen.getByText(/This browser could not save the draft/)).toBeInTheDocument()
  const leaving = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(leaving)
  expect(leaving.defaultPrevented).toBe(true)
})

it('submits with Ctrl/Cmd+Enter but leaves Enter and IME confirmation alone', async () => {
  const onCreate = vi.fn()
  render(<BookCreator onCreate={onCreate} />)
  type('概率')
  fireEvent.keyDown(intentField(), { key: 'Enter' })
  fireEvent.keyDown(intentField(), { key: 'Enter', ctrlKey: true, isComposing: true })
  expect(onCreate).not.toHaveBeenCalled()
  fireEvent.keyDown(intentField(), { key: 'Enter', metaKey: true })
  await waitFor(() => expect(onCreate).toHaveBeenCalledOnce())
})

it('keeps proposal edits for the same proposal until they are discarded', () => {
  const proposal: BookProposal = {
    title: 'Attention', description: '', scope: '', target_level: '', estimated_chapters: 5,
    rationale: '',
  }
  const show = (current: BookProposal) => (
    <BookCreator
      onCreate={vi.fn()}
      book={{ id: 'bk-1' } as Book}
      proposal={current}
      onConfirmProposal={vi.fn()}
    />
  )
  const title = () => screen.getByRole('textbox', { name: 'Title' })
  const first = render(show(proposal))
  fireEvent.change(title(), { target: { value: 'My title' } })
  first.unmount()

  const second = render(show(proposal))
  expect(title()).toHaveValue('My title')
  second.unmount()
  const third = render(show({ ...proposal, scope: 'regenerated' }))
  expect(title()).toHaveValue('Attention')
  third.unmount()

  render(show(proposal))
  fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }))
  expect(title()).toHaveValue('Attention')
})

it('says a request is running and offers no second one', () => {
  const onCreate = vi.fn()
  const { rerender } = render(<BookCreator onCreate={onCreate} />)
  type('Probability')
  rerender(<BookCreator onCreate={onCreate} loading />)
  expect(screen.getByRole('status')).toHaveTextContent('Your proposal is being generated.')
  expect(screen.getByRole('button', { name: 'Generate proposal' })).toBeDisabled()
  fireEvent.keyDown(intentField(), { key: 'Enter', ctrlKey: true })
  expect(onCreate).not.toHaveBeenCalled()
  rerender(<BookCreator onCreate={onCreate} />)
  expect(screen.getByRole('button', { name: 'Generate proposal' })).toBeEnabled()
})

it.each([
  ['account', () => signIn('bob')],
  ['workspace', () => rememberWorkspaceId('w2')],
])('does not send to another %s when it changes while sources are read', async (_name, change) => {
  sources.candidates = [{ key: 'file-1', kind: 'file', sourceId: 'notes.pdf', label: 'notes.pdf' }]
  let read!: (value: unknown) => void
  sources.hydrate.mockReturnValue(new Promise(resolve => { read = resolve }))
  const onCreate = vi.fn()
  render(<BookCreator onCreate={onCreate} />)
  type('Probability')
  fireEvent.click(screen.getByText('sources 0'))
  fireEvent.click(screen.getByRole('button', { name: 'Generate proposal' }))
  act(change)
  await act(async () => read({ source_id: 'notes.pdf' }))
  expect(onCreate).not.toHaveBeenCalled()
})

it('sends the reader to the library first when the outcome is unknown', async () => {
  const onCreate = vi.fn()
  const onCheckBooks = vi.fn()
  const error = new BookSocketOutcomeUnknownError(
    'Book WebSocket operation timed out waiting for create_result'
  )
  const { rerender } = render(<BookCreator onCreate={onCreate} onCheckBooks={onCheckBooks} />)
  type('Probability')
  rerender(
    <BookCreator
      onCreate={onCreate}
      onCheckBooks={onCheckBooks}
      failure={{ step: 'create', error }}
    />
  )
  const alert = screen.getByRole('alert')
  expect(alert).toHaveTextContent('It is not clear whether your proposal was generated')
  expect(alert).toHaveTextContent('may still be generating')
  expect(alert).not.toHaveTextContent('Could not generate the proposal')
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
  expect(intentField()).toHaveValue('Probability')

  fireEvent.click(screen.getByRole('button', { name: 'Check books' }))
  expect(onCheckBooks).toHaveBeenCalledOnce()
  expect(onCreate).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Send again anyway' }))
  await waitFor(() => expect(onCreate).toHaveBeenCalledOnce())
  expect(onCreate.mock.calls[0][0]).toMatchObject({ user_intent: 'Probability' })
})

it('still calls it a failure when the server answered or was never asked', () => {
  for (const message of ['Request timed out', 'Book WebSocket connection failed']) {
    const view = render(
      <BookCreator
        onCreate={vi.fn()}
        onCheckBooks={vi.fn()}
        failure={{ step: 'create', error: new Error(message) }}
      />
    )
    expect(screen.getByRole('alert')).toHaveTextContent('Could not generate the proposal')
    expect(screen.queryByRole('button', { name: 'Check books' })).toBeNull()
    view.unmount()
  }
})
