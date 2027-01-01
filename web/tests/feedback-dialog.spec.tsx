import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { FeedbackDialog } from '@/components/feedback/FeedbackDialog'
import { GitHubAccountField } from '@/components/feedback/GitHubAccountField'
import { copyText } from '@/lib/clipboard'
import { feedbackPage, type GitHubConnection } from '@/lib/feedback-api'

vi.mock('next/navigation', () => ({ usePathname: () => '/partners/my-private-tutor' }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, args?: Record<string, unknown>) =>
      args ? `${key} ${Object.values(args).join(' ')}` : key,
  }),
}))
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({ language: 'zh' }) }))
vi.mock('@/lib/clipboard', () => ({ copyText: vi.fn(async () => undefined) }))

const connection = (patch: Partial<GitHubConnection> = {}): GitHubConnection => ({
  available: true,
  state: 'disconnected',
  login: '',
  user_code: '',
  verification_uri: '',
  interval: 0,
  problem: null,
  ...patch,
})
const waiting = connection({
  state: 'waiting',
  user_code: 'ABCD-1234',
  verification_uri: 'https://github.com/login/device',
  interval: 5,
})
const preview = {
  title: 'It spins',
  body: 'It spins forever.\n\n- DeepTutor Version: 1.8.0\n\n<!-- deeptutor-feedback kind=bug install=docker os=linux -->',
  web_url: 'https://github.com/HKUDS/DeepTutor/issues/new?template=bug_report.yml',
  web_url_filled: true,
}

type Answer = { status?: number; body: unknown }
let answers: Record<string, Answer>
let sent: { route: string; body: unknown }[]

beforeEach(() => {
  sessionStorage.clear()
  vi.mocked(copyText).mockClear()
  sent = []
  answers = {
    'POST /api/feedback/preview': { body: preview },
    'GET /api/feedback/github': { body: connection() },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const route = `${init?.method ?? 'GET'} ${String(url).split('?')[0]}`
      sent.push({ route, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      const answer = answers[route]
      if (!answer) throw new Error(`unexpected request: ${route}`)
      return new Response(JSON.stringify(answer.body), { status: answer.status ?? 200 })
    })
  )
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const button = (name: string) => screen.getByRole('button', { name })
const write = (text = 'It spins forever.') =>
  fireEvent.change(screen.getByRole('textbox', { name: 'feedback.content' }), {
    target: { value: text },
  })
/** Let pending work finish, and *ms* pass on a fake clock. */
const pass = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
async function review() {
  write()
  fireEvent.click(button('feedback.review'))
  await screen.findByRole('textbox', { name: 'Title' })
}

it('files the reviewed text under the connected name and forgets the draft', async () => {
  answers['GET /api/feedback/github'].body = connection({ state: 'connected', login: 'octocat' })
  answers['POST /api/feedback/issues'] = {
    status: 201,
    body: { number: 42, url: 'https://github.com/HKUDS/DeepTutor/issues/42' },
  }
  render(<FeedbackDialog close={vi.fn()} />)
  expect(button('feedback.review')).toBeDisabled()
  fireEvent.click(screen.getByRole('radio', { name: 'feedback.kinds.idea' }))
  await review()

  expect(screen.getByText(/DeepTutor Version: 1\.8\.0/)).toBeVisible()
  expect(screen.queryByText(/deeptutor-feedback/)).toBeNull()
  expect(screen.getByText('feedback.postingAs octocat')).toBeVisible()
  fireEvent.change(screen.getByRole('textbox', { name: 'Title' }), {
    target: { value: 'Setup spins' },
  })
  fireEvent.click(button('feedback.send'))

  expect(await screen.findByRole('link', { name: 'feedback.viewIssue 42' })).toHaveAttribute(
    'href',
    'https://github.com/HKUDS/DeepTutor/issues/42'
  )
  expect(sent.at(-1)).toEqual({
    route: 'POST /api/feedback/issues',
    body: {
      kind: 'idea',
      content: 'It spins forever.',
      title: 'Setup spins',
      page: '/partners',
      language: 'zh',
    },
  })
  expect(sessionStorage.length).toBe(0)
})

it('shows the code, waits for the approval and then offers to send', async () => {
  answers['POST /api/feedback/github/connect'] = { body: waiting }
  answers['POST /api/feedback/github/poll'] = { body: waiting }
  render(<FeedbackDialog close={vi.fn()} />)
  await review()
  expect(screen.queryByRole('button', { name: 'feedback.send' })).toBeNull()

  vi.useFakeTimers()
  fireEvent.click(button('feedback.connect'))
  await pass()
  expect(screen.getByText('ABCD-1234')).toBeVisible()
  expect(screen.getByRole('note')).toHaveTextContent('feedback.codeWarning')
  expect(screen.queryByRole('textbox', { name: 'Title' })).toBeNull()
  expect(screen.getByRole('link', { name: 'feedback.openGitHub' })).toHaveAttribute(
    'href',
    'https://github.com/login/device'
  )
  await pass(6000)
  expect(screen.getByText('ABCD-1234')).toBeVisible()

  answers['POST /api/feedback/github/poll'].body = connection({
    state: 'connected',
    login: 'octocat',
  })
  await pass(6000)
  expect(button('feedback.send')).toBeEnabled()
  expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('It spins')
  expect(sent.filter(({ route }) => route.endsWith('/poll'))).toHaveLength(2)
})

it('says so when the approval is refused, and lets the reader start over', async () => {
  answers['GET /api/feedback/github'].body = waiting
  answers['POST /api/feedback/github/poll'] = { body: connection({ problem: 'denied' }) }
  vi.useFakeTimers()
  render(<FeedbackDialog close={vi.fn()} />)
  // Reopened while the code still waits: the approval comes first, the text after it.
  write()
  fireEvent.click(button('feedback.review'))
  await pass()
  expect(screen.getByText('ABCD-1234')).toBeVisible()
  await pass(6000)
  expect(screen.getByRole('alert')).toHaveTextContent('feedback.problems.denied')
  expect(button('feedback.connect')).toBeEnabled()
  expect(screen.getByRole('textbox', { name: 'Title' })).toBeVisible()
})

it('opens the form on GitHub where signing in is not set up', async () => {
  answers['GET /api/feedback/github'].body = connection({ available: false })
  render(<FeedbackDialog close={vi.fn()} />)
  await review()
  const form = screen.getByRole('link', { name: 'feedback.openForm' })
  expect(form).toHaveAttribute('href', preview.web_url)
  fireEvent.click(form)
  expect(copyText).not.toHaveBeenCalled()
  expect(screen.queryByRole('button', { name: 'feedback.connect' })).toBeNull()
})

it('copies text that does not fit in the link', async () => {
  answers['GET /api/feedback/github'].body = connection({ available: false })
  answers['POST /api/feedback/preview'].body = { ...preview, web_url_filled: false }
  render(<FeedbackDialog close={vi.fn()} />)
  await review()
  fireEvent.click(screen.getByRole('link', { name: 'feedback.openForm' }))
  expect(copyText).toHaveBeenCalledWith('It spins forever.\n\n- DeepTutor Version: 1.8.0')
  expect(await screen.findByText('feedback.paste')).toBeVisible()
})

it('does not invite a second issue when GitHub never confirmed the first', async () => {
  answers['GET /api/feedback/github'].body = connection({ state: 'connected', login: 'octocat' })
  answers['POST /api/feedback/issues'] = {
    status: 502,
    body: { detail: { error_code: 'github_unconfirmed', message: 'x' } },
  }
  render(<FeedbackDialog close={vi.fn()} />)
  await review()
  fireEvent.click(button('feedback.send'))
  expect(await screen.findByRole('alert')).toHaveTextContent('feedback.problems.github_unconfirmed')
  expect(screen.getByRole('link', { name: 'feedback.myIssues' })).toBeVisible()
})

it('asks to connect again when GitHub ended the connection', async () => {
  answers['GET /api/feedback/github'].body = connection({ state: 'connected', login: 'octocat' })
  answers['POST /api/feedback/issues'] = {
    status: 409,
    body: { detail: { error_code: 'github_reconnect', message: 'x' } },
  }
  render(<FeedbackDialog close={vi.fn()} />)
  await review()
  answers['GET /api/feedback/github'].body = connection()
  fireEvent.click(button('feedback.send'))
  await waitFor(() => expect(button('feedback.connect')).toBeEnabled())
})

it('keeps the text when the form is closed and opened again', () => {
  const { unmount } = render(<FeedbackDialog close={vi.fn()} />)
  fireEvent.click(screen.getByRole('radio', { name: 'feedback.kinds.docs' }))
  write('The install page is out of date.')
  unmount()
  render(<FeedbackDialog close={vi.fn()} />)
  expect(screen.getByRole('radio', { name: 'feedback.kinds.docs' })).toBeChecked()
  expect(screen.getByRole('textbox', { name: 'feedback.content' })).toHaveValue(
    'The install page is out of date.'
  )
})

it('names the page without the names and ids that follow it', () => {
  expect(feedbackPage('/settings/llm')).toBe('/settings/llm')
  expect(feedbackPage('/learning/books/bk_12/read')).toBe('/learning/books')
  expect(feedbackPage('/chat/3f2a')).toBe('/chat')
  expect(feedbackPage('/partners/my-private-tutor')).toBe('/partners')
  expect(feedbackPage('/settings/about')).toBe('')
  expect(feedbackPage('/')).toBe('')
})

it('connects and disconnects GitHub from the profile', async () => {
  answers['POST /api/feedback/github/connect'] = { body: waiting }
  answers['POST /api/feedback/github/poll'] = {
    body: connection({ state: 'connected', login: 'octocat' }),
  }
  answers['DELETE /api/feedback/github'] = { body: connection() }
  vi.useFakeTimers()
  render(<GitHubAccountField />)
  await pass()
  fireEvent.click(button('feedback.connect'))
  await pass()
  expect(screen.getByText('ABCD-1234')).toBeVisible()
  expect(screen.getByRole('note')).toHaveTextContent('feedback.codeWarning')
  await pass(6000)
  expect(screen.getByText('@octocat')).toBeVisible()
  fireEvent.click(button('feedback.disconnect'))
  await pass()
  expect(button('feedback.connect')).toBeEnabled()
})

it('leaves GitHub out of the profile where signing in is not set up', async () => {
  answers['GET /api/feedback/github'].body = connection({ available: false })
  vi.useFakeTimers()
  const { container } = render(<GitHubAccountField />)
  await pass()
  expect(container).toBeEmptyDOMElement()
})
