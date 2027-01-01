import { act, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useSyncExternalStore } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SpaceQuestionsPage from '@/app/(shell)/(utility)/space/questions/page'
import {
  bankReturnQuery,
  readBankList,
  writeBankList,
} from '@/components/space/question-bank/bank-list-query'
import { initI18n } from '@/i18n/init'
import * as notebook from '@/lib/notebook-api'
import type { NotebookEntry } from '@/lib/notebook-api'
import * as practice from '@/lib/practice-api'

// The address as Next reports it: history writes re-render its readers.
const address = vi.hoisted(() => {
  const listeners = new Set<() => void>()
  return {
    listeners,
    go(url: string) {
      window.history.replaceState(null, '', url)
    },
  }
})
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: address.go, push: address.go }),
  usePathname: () => '/space/questions',
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore(
        listener => {
          address.listeners.add(listener)
          return () => address.listeners.delete(listener)
        },
        () => window.location.search
      )
    ),
}))
vi.mock('next/link', () => ({
  default: ({ href, children, 'aria-label': name }: React.ComponentProps<'a'>) => (
    <a href={href} aria-label={name}>
      {children}
    </a>
  ),
}))
vi.mock('next/dynamic', () => ({
  default:
    () =>
    ({ content }: { content: string }) => <div>{content}</div>,
}))
vi.mock('@/lib/notebook-api', async original => ({
  ...(await original<typeof notebook>()),
  listNotebookEntries: vi.fn(),
  listCategories: vi.fn(),
  getQuestionBankStats: vi.fn(),
  listQuestionBankMaterials: vi.fn(),
}))
vi.mock('@/lib/practice-api', async original => ({
  ...(await original<typeof practice>()),
  getPracticeSummary: vi.fn(),
  getPracticeQuestion: vi.fn(),
}))
vi.mock('@/components/learning/practice/PracticeSession', () => ({
  PracticeSession: ({ ids, onClose }: { ids: number[]; onClose: () => void }) => (
    <button onClick={onClose}>Back from {ids.join()}</button>
  ),
}))
initI18n('en')
// The whole page is slow to render on a busy machine; the assertions are unchanged.
configure({ asyncUtilTimeout: 5000 })
vi.setConfig({ testTimeout: 20_000 })

const entry = {
  id: 9,
  question: 'Synthetic question',
  question_type: 'short_answer',
  options: {},
  correct_answer: 'Yes',
  explanation: '',
  difficulty: '',
  source: 'manual',
  bookmarked: true,
  categories: [],
  session_id: '',
  created_at: 1,
  updated_at: 1,
} as unknown as NotebookEntry

const original = window.history.replaceState
const lastFilter = () => vi.mocked(notebook.listNotebookEntries).mock.lastCall?.[0]
const list = () => vi.mocked(notebook.listNotebookEntries)

beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState = function (...args) {
    original.apply(window.history, args)
    address.listeners.forEach(listener => listener())
  }
  window.history.replaceState(null, '', '/space/questions?dt_workspace=astro')
  list().mockResolvedValue({ items: [entry], total: 150 })
  vi.mocked(notebook.listCategories).mockResolvedValue([
    { id: 5, name: 'Stars', entry_count: 1, created_at: 1 },
  ])
  vi.mocked(notebook.getQuestionBankStats).mockResolvedValue({
    total: 150,
    wrong: 0,
    unresolved: 0,
    bookmarked: 1,
    uncategorized: 0,
  })
  vi.mocked(notebook.listQuestionBankMaterials).mockResolvedValue([])
  vi.mocked(practice.getPracticeSummary).mockResolvedValue({
    total: 150,
    mistakes: 0,
    due: 0,
    overdue: 0,
    reviewed_today: 0,
    next_due_at: null,
    day_end: 1,
    timezone: 'UTC',
  })
})
afterEach(() => {
  window.history.replaceState = original
  window.history.replaceState(null, '', '/')
})

it('round-trips every part of the list and ignores what it does not know', () => {
  const query = 'tag=5&q=two+words&source=book&material=b%2F1&trend=improved&sort=oldest&page=3'
  const state = readBankList(new URLSearchParams(query))
  expect(state).toEqual({
    scope: { kind: 'category', categoryId: 5 },
    filters: { source: 'book', materialId: 'b/1', scoreTrend: 'improved' },
    search: 'two words',
    sort: 'oldest',
    page: 2,
  })
  expect(writeBankList(new URLSearchParams(), state).toString()).toBe(query)
  expect(
    bankReturnQuery(
      new URLSearchParams(
        'show=x&tag=-1&source=x&trend=x&sort=x&page=0&create=1&dt_workspace=other'
      )
    ).toString()
  ).toBe('')
  expect(bankReturnQuery(new URLSearchParams('view=mistakes&show=bookmarked')).toString()).toBe(
    'show=bookmarked&view=mistakes'
  )
})

const query = 'show=bookmarked&q=synthetic&sort=oldest&page=2'

it.each([
  { options: { A: 'Alpha', B: 'Beta', C: 'A   B' }, key: 'A B', marked: ['A.', 'B.'] },
  { options: { C: 'A   B', B: 'Beta', A: 'Alpha' }, key: 'A B', marked: ['B.', 'A.'] },
  { options: { C: 'Gamma', B: 'A,C', A: 'Alpha' }, key: 'A,C', marked: ['C.', 'A.'] },
])('marks stored multi-select labels on both sides for $key', async ({ options, key, marked }) => {
  list().mockResolvedValue({
    items: [{
      ...entry,
      question_type: 'multiple_select',
      options,
      correct_answer: key,
      user_answer: key,
      result: 'correct',
      is_correct: true,
    }],
    total: 1,
  })
  render(<SpaceQuestionsPage />)
  const card = (await screen.findByText('Synthetic question')).closest('li')!
  const summary = within(card).getByText('Answer and explanation')
  if (!summary.closest('details')?.open) fireEvent.click(summary)
  const markedLabels = (marker: RegExp) => within(card).queryAllByText(marker)
    .map(node => node.parentElement?.firstElementChild?.textContent)
  await within(card).findAllByText(/Your pick/)
  expect.soft(markedLabels(/✓ Correct/), 'reference answer').toEqual(marked)
  expect.soft(markedLabels(/Your pick/), 'user answer').toEqual(marked)
})

it('writes the view, search, sort and page into the address and the editor links', async () => {
  render(<SpaceQuestionsPage />)
  await screen.findByText('Synthetic question')
  fireEvent.click(screen.getByText('Marked'))
  fireEvent.change(screen.getByPlaceholderText('Search questions and answers…'), {
    target: { value: 'synthetic' },
  })
  fireEvent.click(screen.getByText('Newest first'))
  await waitFor(() =>
    expect(lastFilter()).toMatchObject({ bookmarked: true, search: 'synthetic', sort: 'oldest' })
  )
  await waitFor(() => expect(screen.getByText('Next page')).toBeEnabled())
  fireEvent.click(screen.getByText('Next page'))
  await waitFor(() => expect(lastFilter()).toMatchObject({ offset: 60 }))
  await waitFor(() => expect(window.location.search).toBe(`?dt_workspace=astro&${query}`))
  expect(screen.getByLabelText('Edit question')).toHaveAttribute(
    'href',
    `/space/questions/9/edit?${query}&dt_workspace=astro`
  )
  expect(screen.getByText('New question').closest('a')).toHaveAttribute(
    'href',
    `/space/questions/new?${query}&dt_workspace=astro`
  )
})

it('returns from practice to the same view, search, sort and page', async () => {
  window.history.replaceState(null, '', `/space/questions?dt_workspace=astro&${query}`)
  render(<SpaceQuestionsPage />)
  await screen.findByText('Synthetic question')
  fireEvent.click(screen.getByText('Practice this page'))
  list().mockClear()
  fireEvent.click(screen.getByText('Back from 9'))
  await screen.findByText('Synthetic question')
  expect(screen.getByText('Marked')).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByPlaceholderText('Search questions and answers…')).toHaveValue('synthetic')
  // Past the search debounce, which used to send the list back to page one.
  await act(() => new Promise(resolve => setTimeout(resolve, 300)))
  expect(list()).toHaveBeenCalledTimes(1)
  expect(lastFilter()).toMatchObject({
    bookmarked: true,
    search: 'synthetic',
    sort: 'oldest',
    offset: 60,
  })
})

it('follows a link to the bare list, and filters each collection separately', async () => {
  window.history.replaceState(null, '', '/space/questions?show=bookmarked&dt_workspace=astro')
  render(<SpaceQuestionsPage />)
  await waitFor(() => expect(lastFilter()).toMatchObject({ bookmarked: true }))
  act(() => address.go('/space/questions?dt_workspace=astro'))
  await waitFor(() => expect(lastFilter()?.bookmarked).toBeUndefined())
  expect(screen.getByText('All')).toHaveAttribute('aria-pressed', 'true')

  fireEvent.click(screen.getByText('Marked'))
  expect(window.location.search).toContain('show=bookmarked')
  fireEvent.click(screen.getByRole('tab', { name: /Mistakes/ }))
  expect(window.location.search).toBe('?dt_workspace=astro&view=mistakes')
  await waitFor(() => expect(lastFilter()).toMatchObject({ mistakes_only: true }))
  expect(lastFilter()?.bookmarked).toBeUndefined()
})

it('drops a tag, a material and a page that this workspace does not have', async () => {
  list().mockImplementation(async filter => ({
    items: filter?.offset ? [] : [entry],
    total: 1,
  }))
  window.history.replaceState(
    null,
    '',
    '/space/questions?tag=77&material=gone&page=40&dt_workspace=astro'
  )
  render(<SpaceQuestionsPage />)
  await screen.findByText('Synthetic question')
  await waitFor(() => expect(window.location.search).toBe('?dt_workspace=astro'))
  expect(lastFilter()).toMatchObject({ offset: 0 })
  expect(lastFilter()?.category_id).toBeUndefined()
  expect(list().mock.calls.length).toBeLessThan(5)
})
