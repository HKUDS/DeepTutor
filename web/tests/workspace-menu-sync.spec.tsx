import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { WorkspaceMenu } from '@/components/sidebar/WorkspaceMenu'
import { WorkspacePill } from '@/components/workspaces/WorkspacePill'
import { resetChatWorkspacesCache } from '@/lib/chat-workspaces-cache'
import { clearClientCache } from '@/lib/client-cache'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'
import { notifySessionsChanged } from '@/lib/session-events'
import { saveWorkspace, type ChatWorkspaceRegistration } from '@/lib/workspaces-api'

const fixture = vi.hoisted(() => ({ query: new URLSearchParams(), api: vi.fn(), select: vi.fn() }))
vi.mock('next/navigation', () => ({ usePathname: () => '/chat', useSearchParams: () => fixture.query }))
vi.mock('@/lib/api', () => ({ apiFetch: fixture.api, apiUrl: (path: string) => path }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }) }))
vi.mock('@/components/sidebar/VersionBadge', () => ({ VersionBadge: () => null }))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ enabled: false, isAdmin: true, statusAvailable: true }) }))
vi.mock('@/lib/workspace-scope', async original => ({
  ...(await original<typeof import('@/lib/workspace-scope')>()), selectWorkspace: fixture.select,
}))

const row = (id: string, name = id, patch: Partial<ChatWorkspaceRegistration> = {}): ChatWorkspaceRegistration => ({
  workspace_id: id, display_name: name, kind: 'workspace', status: 'ready', archived: false,
  follows_root: true, path: `/${id}`, error: '', created_at: '', ...patch,
})
const respond = (json: unknown, status = 200) => new Response(JSON.stringify(json), { status })

/** Every list request waits until the test answers it; `lists[n]` is the nth. */
let lists: { answer: (rows: ChatWorkspaceRegistration[]) => Promise<void>; fail: () => Promise<void> }[]
let saved: ChatWorkspaceRegistration

const at = (id: string) => {
  window.history.replaceState(null, '', `/chat?dt_workspace=${id}`)
  fixture.query = new URLSearchParams(window.location.search)
}
const trigger = () => document.querySelector<HTMLElement>('.dt-workspace-trigger')!
const open = () => fireEvent.click(trigger())
/** What each item says, without the letter tile drawn beside it. */
const items = () => within(screen.getByRole('menu')).getAllByRole('menuitem').map(item =>
  [...item.children].filter(child => !child.matches('[aria-hidden]')).map(child => child.textContent).join(''))

beforeEach(() => {
  lists = []
  resetChatWorkspacesCache()
  clearClientCache()
  updateRecoveryPrincipal({ enabled: false, authenticated: false })
  at('')
  fixture.api.mockImplementation((_url: string, init?: RequestInit) => {
    if (init?.method) return Promise.resolve(respond({ workspace: saved }))
    return new Promise<Response>(resolve => {
      lists.push({
        answer: rows => act(async () => { resolve(respond({ workspaces: rows })) }),
        fail: () => act(async () => { resolve(respond({ detail: 'offline' }, 503)) }),
      })
    })
  })
})
afterEach(cleanup)

it('calls a workspace unavailable only once the list has answered without it', async () => {
  at('new')
  render(<WorkspaceMenu />)
  expect(trigger()).toHaveTextContent('Loading…')
  await lists[0].answer([row('other')])
  expect(trigger()).toHaveTextContent('Workspace unavailable')
})

it('reports a failed list as a failure and recovers through Retry without losing focus', async () => {
  at('new')
  render(<WorkspaceMenu />)
  open()
  await lists[0].fail()
  expect(trigger()).toHaveTextContent('Failed to load workspaces')
  const retry = screen.getByRole('menuitem', { name: /Retry/ })
  retry.focus()
  fireEvent.click(retry)
  fireEvent.click(retry)
  expect(lists).toHaveLength(2)
  expect(retry).toHaveFocus()
  await lists[1].answer([row('new', 'Synthetic')])
  expect(trigger()).toHaveTextContent('Synthetic')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByRole('menu')).toContainElement(document.activeElement as HTMLElement)
  expect(fixture.select).not.toHaveBeenCalled()
})

it('keeps the known rows usable when a refresh fails', async () => {
  at('a')
  render(<WorkspaceMenu />)
  await lists[0].answer([row('a', 'Algebra')])
  act(notifySessionsChanged)
  await lists[1].fail()
  open()
  expect(trigger()).toHaveTextContent('Algebra')
  expect(items()).toContain('Algebra')
})

it('joins the request in flight, so opening the menu cannot postpone the answer', async () => {
  render(<WorkspaceMenu />)
  open()
  expect(lists).toHaveLength(1)
  expect(screen.getByRole('status')).toHaveTextContent('Loading…')
  await lists[0].answer([row('a', 'Algebra')])
  expect(items()).toEqual(['General workspace', 'Algebra', 'Manage workspaces'])
})

it('holds the height it opened with, so late rows cannot move what is below', async () => {
  const height = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(160)
  render(<WorkspaceMenu />)
  open()
  const group = screen.getByRole('group', { name: 'Workspace' })
  height.mockReturnValue(320)
  await lists[0].answer(Array.from({ length: 9 }, (_, index) => row(`w${index}`)))
  expect(group.style.height).toBe('160px')
})

it('shows a created workspace at once, before and despite the next list', async () => {
  render(<WorkspaceMenu />)
  await lists[0].answer([row('a', 'Algebra')])
  act(notifySessionsChanged)
  saved = row('new', 'Synthetic')
  await act(async () => { await saveWorkspace({ name: 'Synthetic' }) })
  // A list requested before the creation may answer after it.
  await lists[1].answer([row('a', 'Algebra')])
  open()
  expect(items()).toEqual(['General workspace', 'Algebra', 'Synthetic', 'Manage workspaces'])
  await lists[2].fail()
  expect(items()).toContain('Synthetic')
})

it('names a new workspace on the page opened from its row', async () => {
  const settings = render(<WorkspaceMenu />)
  await lists[0].answer([row('a', 'Algebra')])
  saved = row('new', 'Synthetic')
  await act(async () => { await saveWorkspace({ name: 'Synthetic' }) })
  settings.unmount()
  at('new')
  render(<WorkspaceMenu />)
  expect(trigger()).toHaveTextContent('Synthetic')
  open()
  expect(screen.getByRole('menuitem', { name: /Synthetic/ })).toHaveAttribute('aria-current', 'page')
})

it('follows a rename and drops an archived workspace from the choices', async () => {
  at('a')
  render(<WorkspaceMenu />)
  await lists[0].answer([row('a', 'Algebra'), row('b', 'Biology')])
  saved = row('a', 'Calculus')
  await act(async () => { await saveWorkspace({ name: 'Calculus' }, 'a') })
  expect(trigger()).toHaveTextContent('Calculus')
  saved = row('b', 'Biology', { archived: true })
  await act(async () => { await saveWorkspace({ archived: true }, 'b') })
  open()
  expect(items()).toEqual(['General workspace', 'Calculus', 'Manage workspaces'])
})

it('says so when the current workspace is gone, without moving to General', async () => {
  at('a')
  render(<WorkspaceMenu />)
  await lists[0].answer([row('a', 'Algebra')])
  act(notifySessionsChanged)
  await lists[1].answer([])
  expect(trigger()).toHaveTextContent('Workspace unavailable')
  expect(fixture.select).not.toHaveBeenCalled()
})

it('ignores a save and a list that settle after the account changed', async () => {
  updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'first' })
  render(<WorkspaceMenu />)
  let finish!: (value: Response) => void
  fixture.api.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve }))
  const saving = saveWorkspace({ name: 'Private' })
  act(() => updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'second' }))
  await act(async () => { finish(respond({ workspace: row('private', 'Private') })); await saving })
  await lists[0].answer([row('private', 'Private')])
  open()
  expect(screen.queryByText('Private')).toBeNull()
  await lists.at(-1)!.answer([row('own', 'Own')])
  expect(items()).toEqual(['General workspace', 'Own', 'Manage workspaces'])
})

it('opens on the current workspace, moves by arrows and returns focus to the trigger', async () => {
  at('b')
  render(<WorkspaceMenu />)
  await lists[0].answer([row('a', 'Algebra'), row('b', 'Biology')])
  open()
  expect(screen.getByRole('menuitem', { name: /Biology/ })).toHaveFocus()
  fireEvent.keyDown(document, { key: 'ArrowUp' })
  expect(screen.getByRole('menuitem', { name: /Algebra/ })).toHaveFocus()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(trigger()).toHaveFocus()
  open()
  await userEvent.keyboard('{Enter}')
  expect(fixture.select).not.toHaveBeenCalled()
  expect(screen.queryByRole('menu')).toBeNull()
  expect(trigger()).toHaveFocus()
})

it.each(['loading', 'failed', 'gone'])('stays on the current workspace when Enter follows opening a %s list', async state => {
  at('new')
  render(<WorkspaceMenu />)
  if (state === 'failed') await lists[0].fail()
  if (state === 'gone') await lists[0].answer([row('other')])
  open()
  expect(document.activeElement).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('menuitem', { name: 'General workspace' })).not.toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(screen.queryByRole('menu')).toBeNull()
  expect(fixture.select).not.toHaveBeenCalled()
})

it('keeps focus on the current workspace while its name arrives among others', async () => {
  at('new')
  render(<WorkspaceMenu />)
  open()
  const focused = document.activeElement
  await lists[0].answer([row('a', 'Algebra'), row('new', 'Synthetic'), row('z', 'Zoology')])
  expect(items()).toEqual(['General workspace', 'Algebra', 'Synthetic', 'Zoology', 'Manage workspaces'])
  expect(screen.getByRole('menuitem', { name: 'Synthetic' })).toBe(focused)
  expect(focused).toHaveFocus()
})

it('still switches to General when it is chosen', async () => {
  at('new')
  render(<WorkspaceMenu />)
  open()
  await userEvent.keyboard('{ArrowUp}{Enter}')
  expect(fixture.select).toHaveBeenCalledWith('', expect.anything())
})

it('gives the composer the same answer as the sidebar while the list loads', async () => {
  at('new')
  render(<><WorkspaceMenu /><WorkspacePill workspaces={[]} workspaceId="new" onSelect={vi.fn()} readOnly /></>)
  expect(screen.queryByText('Workspace unavailable')).toBeNull()
  await lists[0].answer([])
  await waitFor(() => expect(screen.getAllByText('Workspace unavailable').length).toBeGreaterThan(1))
})
