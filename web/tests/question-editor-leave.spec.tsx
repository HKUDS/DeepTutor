/* eslint-disable @next/next/no-html-link-for-pages -- plain links stand in for the page bar */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import QuestionEditor from '@/components/space/question-bank/QuestionEditor'
import { initI18n } from '@/i18n/init'
import { getNotebookEntry, type NotebookEntry } from '@/lib/notebook-api'
import { createBankQuestion, updateBankQuestion } from '@/lib/practice-api'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => router }))
vi.mock('@/lib/notebook-api', () => ({ getNotebookEntry: vi.fn() }))
vi.mock('@/lib/notifications', () => ({ notify: vi.fn() }))
vi.mock('@/lib/practice-api', async original => ({
  ...(await original<typeof import('@/lib/practice-api')>()),
  createBankQuestion: vi.fn(),
  updateBankQuestion: vi.fn(),
}))
initI18n('en')

const entry = {
  id: 9,
  question: 'Synthetic question',
  question_type: 'short_answer',
  options: {},
  correct_answer: 'Synthetic answer',
  explanation: '',
  difficulty: '',
  updated_at: 200,
  categories: [],
} as unknown as NotebookEntry

const EDIT = '/space/questions/9/edit?show=bookmarked&q=synthetic&page=2&dt_workspace=astro'
const LIST = '/space/questions?show=bookmarked&q=synthetic&page=2&dt_workspace=astro'
const confirm = vi.fn()
const followed = vi.fn()

/** The bar's plain way back and another page, as links outside the editor. */
function Page({ entryId }: { entryId?: number }) {
  const follow = (event: React.MouseEvent) => {
    if (!event.defaultPrevented) followed((event.target as HTMLAnchorElement).getAttribute('href'))
    event.preventDefault()
  }
  return (
    <>
      <a href="/space/questions" onClick={follow}>
        Question Bank
      </a>
      <a href="/calendar" onClick={follow}>
        Calendar
      </a>
      <a href="/settings" onClick={follow}>
        Settings
      </a>
      <QuestionEditor entryId={entryId} />
    </>
  )
}
const question = () => screen.getByLabelText('Question')
const type = (value: string) => fireEvent.change(question(), { target: { value } })
const link = (name: string) => fireEvent.click(screen.getByRole('link', { name }))
const button = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const reloadIsStopped = () => {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
}
async function openEditor() {
  const view = render(<Page entryId={9} />)
  await screen.findByDisplayValue(entry.question)
  return view
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('confirm', confirm)
  updateRecoveryPrincipal({ enabled: false, authenticated: false })
  window.history.replaceState(null, '', EDIT)
  vi.mocked(getNotebookEntry).mockResolvedValue(entry)
})
afterEach(() => {
  vi.unstubAllGlobals()
  updateRecoveryPrincipal(null)
  window.history.replaceState(null, '', '/')
})

it('leaves an untouched question without asking and returns to the list it came from', async () => {
  await openEditor()
  expect(reloadIsStopped()).toBe(false)
  link('Question Bank')
  expect(confirm).not.toHaveBeenCalled()
  expect(router.push).toHaveBeenCalledExactlyOnceWith(LIST)
  expect(followed).not.toHaveBeenCalled()
  button('Cancel')
  expect(router.replace).toHaveBeenCalledExactlyOnceWith(LIST)
})

it('asks before a link drops an edit, and keeps the page when refused', async () => {
  await openEditor()
  type('Synthetic question (draft)')
  expect(reloadIsStopped()).toBe(true)

  confirm.mockReturnValue(false)
  link('Question Bank')
  link('Calendar')
  button('Cancel')
  expect(confirm).toHaveBeenCalledTimes(3)
  expect(router.push).not.toHaveBeenCalled()
  expect(router.replace).not.toHaveBeenCalled()
  expect(followed).not.toHaveBeenCalled()
  expect(question()).toHaveValue('Synthetic question (draft)')

  // Settings opens over the page, which stays mounted.
  link('Settings')
  expect(followed).toHaveBeenCalledExactlyOnceWith('/settings')
  expect(confirm).toHaveBeenCalledTimes(3)

  confirm.mockReturnValue(true)
  link('Question Bank')
  expect(router.push).toHaveBeenCalledExactlyOnceWith(LIST)
  expect(reloadIsStopped()).toBe(false)
})

it('stops asking once an edit is undone by hand, and protects a new question too', async () => {
  const view = await openEditor()
  type('Changed')
  type(entry.question)
  expect(reloadIsStopped()).toBe(false)
  view.unmount()

  window.history.replaceState(null, '', '/space/questions/new?dt_workspace=astro')
  render(<Page />)
  expect(reloadIsStopped()).toBe(false)
  fireEvent.change(screen.getByLabelText('Tags'), { target: { value: 'half a tag' } })
  confirm.mockReturnValue(false)
  link('Question Bank')
  expect(router.push).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  button('Cancel')
  expect(router.replace).toHaveBeenCalledExactlyOnceWith('/space/questions?dt_workspace=astro')
})

it('holds Back until the draft is discarded, before the router can follow it', async () => {
  window.history.replaceState({ page: 'list' }, '', LIST)
  window.history.pushState({ page: 'editor' }, '', EDIT)
  const routerPop = vi.fn()
  window.addEventListener('popstate', routerPop)
  try {
    await openEditor()
    type('Changed')
    confirm.mockReturnValue(false)
    window.history.back()
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1))
    expect(routerPop).not.toHaveBeenCalled()
    expect(window.location.pathname + window.location.search).toBe(EDIT)
    expect(window.history.state).toEqual({ page: 'editor' })
    expect(question()).toHaveValue('Changed')

    confirm.mockReturnValue(true)
    window.history.back()
    await waitFor(() => expect(routerPop).toHaveBeenCalledTimes(1))
    expect(window.location.pathname + window.location.search).toBe(LIST)
  } finally {
    window.removeEventListener('popstate', routerPop)
  }
})

it('saves without asking and returns to the same list', async () => {
  vi.mocked(updateBankQuestion).mockResolvedValue(entry)
  await openEditor()
  type('Saved text')
  button('Save changes')
  await waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith(LIST))
  expect(confirm).not.toHaveBeenCalled()
  expect(reloadIsStopped()).toBe(false)
})

it('shows a newly saved question in the unfiltered list', async () => {
  window.history.replaceState(null, '', '/space/questions/new?show=bookmarked&dt_workspace=astro')
  vi.mocked(createBankQuestion).mockResolvedValue(entry)
  render(<Page />)
  type('New')
  fireEvent.change(screen.getByLabelText('Correct answer'), { target: { value: 'Yes' } })
  button('Save')
  await waitFor(() =>
    expect(router.replace).toHaveBeenCalledExactlyOnceWith('/space/questions?dt_workspace=astro')
  )
})

it('recovers a draft closed from code, for that workspace only and against its old version', async () => {
  const view = await openEditor()
  type('Closed by a command')
  // The router has moved on before the editor unmounts.
  window.history.replaceState(null, '', '/chat?dt_workspace=other')
  view.unmount()

  window.history.replaceState(null, '', '/space/questions/9/edit?dt_workspace=other')
  const other = await openEditor()
  expect(screen.queryByText('Recovered draft')).not.toBeInTheDocument()
  other.unmount()

  window.history.replaceState(null, '', EDIT)
  vi.mocked(getNotebookEntry).mockResolvedValue({ ...entry, updated_at: 300 })
  vi.mocked(updateBankQuestion).mockResolvedValue(entry)
  const back = render(<Page entryId={9} />)
  expect(await screen.findByText('Recovered draft')).toBeVisible()
  expect(question()).toHaveValue('Closed by a command')
  button('Save changes')
  await waitFor(() =>
    expect(updateBankQuestion).toHaveBeenCalledWith(
      9,
      expect.objectContaining({ question: 'Closed by a command', updated_at: 200 })
    )
  )
  back.unmount()
  await openEditor()
  expect(screen.queryByText('Recovered draft')).not.toBeInTheDocument()
})

it('can discard a recovered draft, and never recovers one that was given up', async () => {
  const first = await openEditor()
  type('Kept')
  first.unmount()
  const second = render(<Page entryId={9} />)
  await screen.findByText('Recovered draft')
  button('Discard')
  expect(question()).toHaveValue(entry.question)
  expect(screen.queryByText('Recovered draft')).not.toBeInTheDocument()

  type('Given up')
  confirm.mockReturnValue(true)
  button('Cancel')
  second.unmount()
  await openEditor()
  expect(question()).toHaveValue(entry.question)
})

it('keeps a draft whose save fails after the page was closed', async () => {
  let fail!: (error: Error) => void
  vi.mocked(updateBankQuestion).mockImplementationOnce(
    () =>
      new Promise((_, reject) => {
        fail = reject
      })
  )
  const view = await openEditor()
  type('In flight')
  button('Save changes')
  link('Calendar')
  expect(confirm).not.toHaveBeenCalled()
  expect(followed).toHaveBeenCalledWith('/calendar')
  view.unmount()
  await act(async () => fail(new Error('Offline')))
  render(<Page entryId={9} />)
  expect(await screen.findByDisplayValue('In flight')).toBeVisible()
  button('Discard')
})
