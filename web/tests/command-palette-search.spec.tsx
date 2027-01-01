import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { CommandPalette } from '@/components/sidebar/CommandPalette'
import { WorkspaceRuntimeBoundary } from '@/components/workspaces/WorkspaceRuntimeBoundary'
import { initI18n } from '@/i18n/init'
import { clearClientCache } from '@/lib/client-cache'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'

// The hooks and API clients are the real ones: only the network is faked, so
// scoping, late answers and failures are exercised as the browser would.
const push = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => window.location.pathname,
  useSearchParams: () => new URLSearchParams(window.location.search),
}))
vi.mock('@/features/capabilities/useCapabilityCatalog', () => ({ useCapabilityFilter: () => null }))
vi.mock('@/lib/auth', () => ({ fetchAuthStatus: async () => null }))
vi.mock('@/hooks/useModules', async original => ({
  ...(await original<typeof import('@/hooks/useModules')>()),
  useModules: () => ({ modules: null }),
}))

initI18n('en')
Element.prototype.scrollIntoView = vi.fn()

const EMPTY = 'No matching records'
const PATHS = {
  learning: '/api/dashboard/learning-index',
  partners: '/api/partners/navigation',
  knowledge: '/api/knowledge-bases/list',
  notes: '/api/documents',
  favorites: '/api/notebooks',
} as const
type Source = keyof typeof PATHS

const NOTHING: Record<Source, unknown> = {
  learning: { sources: { books: [], mastery: [], reading: [], watching: [], practice: [] }, failed: [] },
  partners: { partners: [], groups: [], sessions: [], unavailable: [] },
  knowledge: [],
  notes: { documents: [] },
  favorites: { notebooks: [] },
}
const base = (name: string, workspace = '') => ({
  id: workspace ? `workspace:${workspace}:kb:${name}` : `account:kb:${name}`,
  name,
  statistics: {},
})
const partner = (name: string) => ({ ...(NOTHING.partners as object), partners: [{ partner_id: 'p1', name }] })
const mastery = (name: string) => ({
  sources: {
    ...(NOTHING.learning as { sources: object }).sources,
    mastery: [{ path_id: 'm1', name, updated_at: 1, content_workspace_id: '', metadata: { goal: name, status: 'active' }, map: { status: 'ready', counts: {} } }],
  },
  failed: [],
})

type Answer = (url: URL) => Response | Promise<Response>
let answers: Record<Source, Answer>
let requests: URL[]
const json = (body: unknown) => () => new Response(JSON.stringify(body))
const down = () => new Response('{}', { status: 503 })
function held() {
  let release!: (body: unknown) => void
  const promise = new Promise<Response>(resolve => {
    release = body => resolve(new Response(JSON.stringify(body)))
  })
  return { answer: () => promise, release: (body: unknown) => act(async () => release(body)) }
}

beforeEach(() => {
  clearClientCache()
  push.mockClear()
  updateRecoveryPrincipal({ enabled: false, authenticated: false })
  window.history.replaceState(null, '', '/chat?dt_workspace=')
  requests = []
  answers = Object.fromEntries(
    (Object.keys(PATHS) as Source[]).map(source => [source, json(NOTHING[source])])
  ) as unknown as Record<Source, Answer>
  vi.stubGlobal('fetch', async (input: string | URL) => {
    const url = new URL(String(input), window.location.origin)
    requests.push(url)
    const source = (Object.keys(PATHS) as Source[]).find(key => PATHS[key] === url.pathname)
    if (!source) throw new Error(`Unexpected request: ${url}`)
    return answers[source](url)
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const palette = (props: Partial<Parameters<typeof CommandPalette>[0]> = {}) => (
  <CommandPalette
    open
    onClose={vi.fn()}
    categories={[]}
    allowedSurfaces={null}
    sessions={[]}
    onNewChat={vi.fn()}
    {...props}
  />
)
const field = () => screen.getByRole('combobox')
const type = (value: string) => fireEvent.change(field(), { target: { value } })
const selected = () => screen.getByRole('option', { selected: true })
const settled = () => waitFor(() => expect(screen.queryByText('Loading…')).toBeNull())

it.each([
  ['knowledge', [base('概率 KB')], '/knowledge-bases/account%3Akb%3A%E6%A6%82%E7%8E%87%20KB', 'Knowledge base'],
  ['notes', { documents: [{ id: 'n1', title: '概率 page', updated_at: 1 }] }, '/co-writer/n1', 'Notebook'],
  ['favorites', { notebooks: [{ id: 'f1', name: '概率 saved', updated_at: 1 }] }, '/notebooks/f1', 'Favorites'],
] as const)('finds %s by name and opens its page', async (source, body, path, kind) => {
  answers[source] = json(body)
  const onClose = vi.fn()
  render(palette({ onClose }))
  type('概率')
  const row = await within(await screen.findByRole('group', { name: 'Resources' })).findByRole('option')
  expect(row).toHaveTextContent(kind)
  fireEvent.keyDown(field(), { key: 'Enter' })
  expect(onClose).toHaveBeenCalledOnce()
  const target = new URL(push.mock.calls[0][0], window.location.origin)
  expect(target.pathname).toBe(path)
  expect(target.searchParams.get('dt_workspace')).toBe('')
})

it('says loading, not empty, until every list has answered', async () => {
  const slow = held()
  answers.knowledge = slow.answer
  render(palette())
  type('概率')
  await act(async () => {})
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  expect(screen.queryByText(EMPTY)).toBeNull()
  await slow.release([base('Algebra')])
  expect(screen.getByText(EMPTY)).toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent(/in this workspace: .*Conversations.*Knowledge base.*Favorites/)
})

it('does not call a cached list empty before its refresh has answered', async () => {
  const first = render(palette())
  type('概率')
  await screen.findByText(EMPTY)
  first.unmount()
  const slow = { knowledge: held(), learning: held(), partners: held() }
  for (const source of ['knowledge', 'learning', 'partners'] as const) answers[source] = slow[source].answer
  render(palette())
  type('概率')
  await act(async () => {})
  expect(screen.queryByText(EMPTY)).toBeNull()
  await slow.learning.release(NOTHING.learning)
  await slow.partners.release(NOTHING.partners)
  expect(screen.queryByText(EMPTY)).toBeNull()
  await slow.knowledge.release([base('概率 KB')])
  expect(screen.getByRole('option')).toHaveTextContent('概率 KB')
})

it('filters late lists by the query on screen, not the one typed when they were asked', async () => {
  const slow = held()
  answers.knowledge = slow.answer
  render(palette())
  type('概率')
  type('algebra')
  await slow.release([base('概率 KB'), base('Algebra')])
  expect(screen.getAllByRole('option').map(row => row.textContent)).toEqual(['AlgebraKnowledge base'])
  const sent = requests.length
  type('概率')
  expect(screen.getByRole('option')).toHaveTextContent('概率 KB')
  expect(requests).toHaveLength(sent)
})

it('names the list that failed, keeps the rest and reads it again on Retry', async () => {
  answers.knowledge = down
  answers.partners = json(partner('概率 tutor'))
  render(palette())
  type('概率')
  expect(await screen.findByText(/Some records could not be loaded\. Knowledge base$/)).toBeInTheDocument()
  expect(screen.getByRole('option')).toHaveTextContent('概率 tutor')
  type('zzz')
  // Not "nothing matches": one list was never read.
  expect(screen.queryByText(EMPTY)).toBeNull()
  answers.knowledge = json([base('zzz base')])
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(field()).toHaveFocus()
  await waitFor(() => expect(screen.getByRole('option')).toHaveTextContent('zzz base'))
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
})

it('reports conversations that are still loading or never loaded', async () => {
  const onRetrySessions = vi.fn()
  const view = render(palette({ sessionsLoading: true }))
  type('zzz')
  await act(async () => {})
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  view.rerender(palette({ sessionsFailed: true, onRetrySessions }))
  await settled()
  expect(screen.getByText(/could not be loaded\. Conversations$/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(onRetrySessions).toHaveBeenCalledOnce()
})

it('moves from Learning to the Partner and opens it, and closes on Escape', async () => {
  answers.learning = json(mastery('概率 path'))
  answers.partners = json(partner('概率 tutor'))
  answers.knowledge = json([base('概率 KB')])
  const onClose = vi.fn()
  render(palette({ onClose }))
  type('概率')
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(3))
  expect(selected()).toHaveTextContent('概率 path')
  fireEvent.keyDown(field(), { key: 'ArrowUp' })
  expect(selected()).toHaveTextContent('概率 KB')
  fireEvent.keyDown(field(), { key: 'ArrowDown' })
  fireEvent.keyDown(field(), { key: 'ArrowDown' })
  expect(selected()).toHaveTextContent('概率 tutor')
  fireEvent.keyDown(field(), { key: 'Enter' })
  expect(push.mock.calls[0][0]).toMatch(/^\/partners\/p1\?/)
  onClose.mockClear()
  fireEvent.keyDown(field(), { key: 'Escape' })
  expect(onClose).toHaveBeenCalledOnce()
})

it('keeps the chosen row when a list arrives above it', async () => {
  const slow = held()
  answers.learning = slow.answer
  answers.partners = json(partner('概率 tutor'))
  answers.knowledge = json([base('概率 KB')])
  render(palette())
  type('概率')
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(2))
  fireEvent.keyDown(field(), { key: 'ArrowDown' })
  expect(selected()).toHaveTextContent('概率 KB')
  await slow.release(mastery('概率 path'))
  expect(screen.getAllByRole('option')).toHaveLength(3)
  expect(selected()).toHaveTextContent('概率 KB')
})

it('leaves Enter and Escape to an input method that is composing', async () => {
  answers.knowledge = json([base('概率 KB')])
  const onClose = vi.fn()
  render(palette({ onClose }))
  type('概率')
  await screen.findByRole('option')
  fireEvent.keyDown(field(), { key: 'Enter', isComposing: true })
  fireEvent.keyDown(field(), { key: 'Escape', isComposing: true })
  expect(onClose).not.toHaveBeenCalled()
  expect(push).not.toHaveBeenCalled()
})

it('says how many match when it lists only the first of them', async () => {
  answers.knowledge = json(Array.from({ length: 9 }, (_, index) => base(`概率 ${index}`)))
  render(palette())
  type('概率')
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(6))
  expect(screen.getByRole('group', { name: 'Resources' })).toHaveTextContent('6 / 9')
})

it('drops an answer for the workspace that was left and never shows its rows', async () => {
  window.history.replaceState(null, '', '/chat?dt_workspace=ws_a')
  const left = held()
  answers.knowledge = url =>
    url.searchParams.get('dt_workspace') === 'ws_a' ? left.answer() : json([base('概率 B', 'ws_b')])()
  const tree = () => <WorkspaceRuntimeBoundary>{palette()}</WorkspaceRuntimeBoundary>
  const view = render(tree())
  await act(async () => {})
  expect(requests.length).toBeGreaterThan(0)
  expect(requests.every(url => url.searchParams.get('dt_workspace') === 'ws_a')).toBe(true)

  window.history.replaceState(null, '', '/chat?dt_workspace=ws_b')
  view.rerender(tree())
  type('概率')
  await screen.findByText('概率 B')
  await left.release([base('概率 A', 'ws_a')])
  expect(screen.getAllByRole('option')).toHaveLength(1)
  expect(screen.queryByText('概率 A')).toBeNull()
  fireEvent.click(screen.getByRole('option'))
  const target = new URL(push.mock.calls[0][0], window.location.origin)
  expect(target.pathname).toBe(`/knowledge-bases/${encodeURIComponent('workspace:ws_b:kb:概率 B')}`)
  expect(target.searchParams.get('dt_workspace')).toBe('ws_b')
})

it('neither asks for nor mentions what a learning account may not open', async () => {
  render(palette({ allowedSurfaces: ['chat', 'reading'] }))
  type('概率')
  await screen.findByText(EMPTY)
  expect(requests.map(url => url.pathname)).toEqual([PATHS.learning])
  expect(screen.getByRole('status')).not.toHaveTextContent(/Knowledge base|Favorites|Partners/)
})
