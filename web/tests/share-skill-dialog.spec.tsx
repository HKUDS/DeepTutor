import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ShareSkillDialog } from '@/components/eduhub/ShareSkillDialog'
import type { GitHubConnection } from '@/lib/feedback-api'

let language = 'zh'
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, args?: Record<string, unknown>) =>
      args ? `${key} ${Object.values(args).join(' ')}` : key,
  }),
}))
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({ language }) }))

const connection = (patch: Partial<GitHubConnection> = {}): GitHubConnection => ({
  available: true,
  state: 'connected',
  login: 'octocat',
  user_code: '',
  verification_uri: '',
  interval: 0,
  problem: null,
  ...patch,
})
const review = {
  name: 'note-quiz',
  files: ['SKILL.md', 'references/rules.md'],
  left_out: ['logo.png'],
  keys: [] as string[],
  origin: '',
  license: '',
  fits: true,
}
const suggestion = {
  name: 'Note quiz',
  name_zh: '笔记测验',
  summary: 'Turns notes into a quiz.',
  summaries: { zh: '把笔记变成小测验。' },
  category: 'academics',
  tags: ['study', 'quiz'],
  notes: ['rules.md 里有同学的名字。'],
}
const SHARE = '/api/skills/note-quiz/share'

type Answer = { status?: number; body: unknown }
let answers: Record<string, Answer | (() => Promise<Answer>)>
let sent: { route: string; body: unknown }[]

beforeEach(() => {
  language = 'zh'
  sent = []
  answers = {
    'GET /api/feedback/github': { body: connection() },
    [`GET ${SHARE}`]: { body: review },
    [`POST ${SHARE}/suggest`]: { body: suggestion },
    [`POST ${SHARE}`]: {
      status: 201,
      body: { number: 42, url: 'https://github.com/HKUDS/DeepTutor/issues/42' },
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const route = `${init?.method ?? 'GET'} ${String(url).split('?')[0]}`
      sent.push({ route, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      const found = answers[route]
      if (!found) throw new Error(`unexpected request: ${route}`)
      const answer = typeof found === 'function' ? await found() : found
      return new Response(JSON.stringify(answer.body), { status: answer.status ?? 200 })
    })
  )
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const show = () => render(<ShareSkillDialog name="note-quiz" close={vi.fn()} />)
const button = (name: string) => screen.getByRole('button', { name })
const box = (name: string) => screen.getByRole('textbox', { name })
const type = (name: string, value: string) => fireEvent.change(box(name), { target: { value } })
const routes = () => sent.map(request => request.route)

it('shares the checked entry only after the reader has agreed', async () => {
  show()
  await waitFor(() => expect(box('eduhub.share.name')).toHaveValue('Note quiz'))
  expect(box('eduhub.share.nameZh')).toHaveValue('笔记测验')
  expect(box('eduhub.share.localSummary')).toHaveValue('把笔记变成小测验。')
  expect(screen.getByText('references/rules.md')).toBeVisible()
  expect(screen.getByText('logo.png')).toBeVisible()
  expect(screen.getByText('rules.md 里有同学的名字。')).toBeVisible()
  expect(screen.getByText('feedback.postingAs octocat')).toBeVisible()

  type('eduhub.share.summary', 'Quizzes students on their own notes.')
  type('eduhub.share.tags', 'study， exam, ')
  expect(button('eduhub.share.send')).toBeDisabled()
  fireEvent.click(screen.getByRole('checkbox', { name: 'eduhub.share.agree' }))
  fireEvent.click(button('eduhub.share.send'))

  expect(await screen.findByRole('link', { name: 'feedback.viewIssue 42' })).toHaveAttribute(
    'href',
    'https://github.com/HKUDS/DeepTutor/issues/42'
  )
  expect(sent.at(-1)).toEqual({
    route: `POST ${SHARE}`,
    body: {
      name: 'Note quiz',
      name_zh: '笔记测验',
      summary: 'Quizzes students on their own notes.',
      summaries: { zh: '把笔记变成小测验。' },
      category: 'academics',
      tags: ['study', 'exam'],
      license: 'MIT',
    },
  })
})

it('keeps what the reader wrote while the model was still writing', async () => {
  let finish: (answer: Answer) => void = () => undefined
  answers[`POST ${SHARE}/suggest`] = () => new Promise(resolve => (finish = resolve))
  show()
  await screen.findByText('eduhub.share.writing')
  type('eduhub.share.name', 'My quiz')
  await act(async () => finish({ body: suggestion }))
  await waitFor(() => expect(box('eduhub.share.summary')).toHaveValue('Turns notes into a quiz.'))
  expect(box('eduhub.share.name')).toHaveValue('My quiz')
})

it('can be filled in by hand when the model fails', async () => {
  language = 'de'
  answers[`GET ${SHARE}`] = { body: { ...review, license: 'GPL-3.0' } }
  answers[`POST ${SHARE}/suggest`] = {
    status: 502,
    body: { detail: { error_code: 'draft_failed', message: '' } },
  }
  show()
  await screen.findByText('eduhub.share.writeYourself')
  // EduHub has no German summaries, and no Chinese name is asked for.
  expect(screen.queryByRole('textbox', { name: 'eduhub.share.localSummary' })).toBeNull()
  expect(screen.queryByRole('textbox', { name: 'eduhub.share.nameZh' })).toBeNull()
  fireEvent.click(screen.getByRole('checkbox'))
  type('eduhub.share.name', 'Quiz')
  type('eduhub.share.summary', 'A quiz.')
  expect(button('eduhub.share.send')).toBeDisabled()
  fireEvent.change(screen.getByRole('combobox', { name: 'eduhub.share.category' }), {
    target: { value: 'educators' },
  })
  fireEvent.click(button('eduhub.share.send'))
  await screen.findByRole('link', { name: 'feedback.viewIssue 42' })
  expect(sent.at(-1)?.body).toMatchObject({ category: 'educators', license: 'GPL-3.0' })
})

it.each([
  [{ keys: ['setup.md:2'] }, 'skill_keys', 'setup.md:2'],
  [{ fits: false }, 'skill_too_large', ''],
])('stops before the model reads a skill that cannot go out: %o', async (patch, code, place) => {
  answers[`GET ${SHARE}`] = { body: { ...review, ...patch } }
  show()
  await screen.findByText(`eduhub.share.problems.${code}`)
  if (place) expect(screen.getByText(place)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'eduhub.share.send' })).toBeNull()
  expect(routes()).not.toContain(`POST ${SHARE}/suggest`)
  fireEvent.click(button('eduhub.share.useAgent'))
  expect(screen.getByText('eduhub.stepPrompt')).toBeVisible()
  fireEvent.click(button('Back'))
  expect(screen.getByText(`eduhub.share.problems.${code}`)).toBeVisible()
})

it('connects first, then asks again whose skill it is', async () => {
  vi.useFakeTimers()
  const pass = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
  const waiting = connection({
    state: 'waiting',
    login: '',
    user_code: 'ABCD-1234',
    verification_uri: 'https://github.com/login/device',
    interval: 5,
  })
  answers['GET /api/feedback/github'] = { body: connection({ state: 'disconnected', login: '' }) }
  answers['POST /api/feedback/github/connect'] = { body: waiting }
  answers['POST /api/feedback/github/poll'] = { body: connection() }
  answers[`GET ${SHARE}`] = { body: { ...review, origin: 'octocat/note-quiz' } }
  show()
  await pass()
  expect(screen.getByText('octocat/note-quiz')).toBeVisible()
  fireEvent.click(button('feedback.connect'))
  await pass()
  expect(screen.getByText('ABCD-1234')).toBeVisible()
  answers[`GET ${SHARE}`] = { body: review }
  await pass(6000)
  await pass()
  expect(box('eduhub.share.name')).toHaveValue('Note quiz')
  expect(button('eduhub.share.send')).toBeDisabled()
})

it('explains a refusal and shows what changed in the skill', async () => {
  show()
  await waitFor(() => expect(box('eduhub.share.name')).toHaveValue('Note quiz'))
  fireEvent.click(screen.getByRole('checkbox'))
  answers[`POST ${SHARE}`] = {
    status: 422,
    body: { detail: { error_code: 'summary_english', message: '' } },
  }
  fireEvent.click(button('eduhub.share.send'))
  await screen.findByText('eduhub.share.problems.summary_english')

  answers[`POST ${SHARE}`] = {
    status: 409,
    body: { detail: { error_code: 'skill_keys', message: '' } },
  }
  answers[`GET ${SHARE}`] = { body: { ...review, keys: ['SKILL.md:9'] } }
  fireEvent.click(button('eduhub.share.send'))
  await screen.findByText('SKILL.md:9')
  expect(screen.getAllByText('eduhub.share.problems.skill_keys')).toHaveLength(1)
})

it('leaves it to the reader’s own agent where signing in is not possible', async () => {
  answers['GET /api/feedback/github'] = {
    body: connection({ available: false, state: 'disconnected', login: '' }),
  }
  show()
  await screen.findByText('eduhub.stepPrompt')
  expect(screen.queryByRole('button', { name: 'Back' })).toBeNull()
})
