import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { Puzzle } from 'lucide-react'
import { FocusAccountMenu } from '@/features/ui-layout/focus/FocusAccountMenu'
import { FocusGreeting } from '@/features/ui-layout/focus/FocusGreeting'
import { saveLocalProfile } from '@/features/ui-layout/focus/useFocusProfile'
import { apiFetch } from '@/lib/api'
import { fetchAuthStatus } from '@/lib/auth'
import { applyExtensionPayload } from '@/lib/settings-extensions'
import { getStoredThemePreference } from '@/lib/theme'
import { UI_LAYOUT_STORAGE_KEY } from '@/lib/ui-layout'

const shell = vi.hoisted(() => ({ setLanguage: vi.fn(), push: vi.fn(), close: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: shell.push }) }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string, args?: { name?: string }) => args?.name ?? key }),
}))
vi.mock('@/lib/api', () => ({ apiFetch: vi.fn(), apiUrl: (path: string) => path }))
vi.mock('@/lib/auth', () => ({ fetchAuthStatus: vi.fn(), logout: vi.fn() }))
vi.mock('@/lib/settings-extensions', () => ({ applyExtensionPayload: vi.fn() }))
vi.mock('@/context/AppShellContext', () => ({
  useAppShell: () => ({ language: 'en', setLanguage: shell.setLanguage }),
}))
vi.mock('@/components/feedback/FeedbackDialog', () => ({
  FeedbackDialog: () => <div role="dialog" />,
}))
vi.mock('@/components/layout/AppShell', () => ({
  useSidebarDrawer: () => ({ close: shell.close }),
}))

/** A server holding `profile`; returns what was PUT to it. */
function serverProfile(profile: { name: string; bio: string } | null, ok = true) {
  const puts: unknown[] = []
  vi.mocked(apiFetch).mockImplementation(async (_url, init) => {
    if (init?.method === 'PUT') puts.push(JSON.parse(String(init.body)))
    return new Response(JSON.stringify({ profile }), {
      status: ok || init?.method !== 'PUT' ? 200 : 500,
    })
  })
  return puts
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  vi.mocked(fetchAuthStatus).mockResolvedValue({ enabled: false, authenticated: false })
  serverProfile(null)
})

const open = async (name = 'profileMenu.local') =>
  fireEvent.click(await screen.findByRole('button', { name }))
const item = (name: string) => screen.getByRole('menuitem', { name })

it('saves a local identity and updates the greeting without reloading', async () => {
  const puts = serverProfile(null)
  render(
    <>
      <FocusAccountMenu collapsed={false} />
      <h1>
        <FocusGreeting fallback="hello" />
      </h1>
    </>
  )
  await open()
  expect(screen.queryByRole('menuitem', { name: 'Sign out' })).toBeNull()
  fireEvent.click(item('My profile'))
  fireEvent.change(screen.getByRole('textbox', { name: 'profileMenu.name' }), {
    target: { value: '  Jamie  ' },
  })
  fireEvent.change(screen.getByRole('textbox', { name: 'profileMenu.bio' }), {
    target: { value: 'Math' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('heading', { name: 'Jamie' })).toBeVisible()
  await open('Jamie')
  fireEvent.click(item('My profile'))
  expect(screen.getByRole('textbox', { name: 'profileMenu.bio' })).toHaveValue('Math')
  expect(puts).toEqual([{ name: 'Jamie', bio: 'Math' }])
  expect(applyExtensionPayload).not.toHaveBeenCalled()
})

it('keeps a picked avatar and ignores one this build does not know', async () => {
  const stored = () => JSON.parse(localStorage.getItem('deeptutor.local-profile.v1')!).image
  saveLocalProfile({ name: 'Jamie', image: 'icon:nope:blue', bio: '' })
  render(<FocusAccountMenu collapsed={false} />)
  await open('Jamie')
  fireEvent.click(item('My profile'))
  expect(screen.queryByRole('button', { name: 'Remove image' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'teal' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'moon' }))
  fireEvent.click(screen.getByRole('button', { name: 'teal' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(stored()).toBe('icon:moon:teal'))
  await open('Jamie')
  fireEvent.click(item('My profile'))
  expect(screen.getByRole('button', { name: 'moon' })).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Remove image' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(stored()).toBe(''))
})

it('hands an earlier browser-only name and bio to the server, and adopts what the server has', async () => {
  saveLocalProfile({ name: 'Jamie', bio: 'Math', image: 'icon:moon:teal' })
  const puts = serverProfile(null)
  const { unmount } = render(<FocusAccountMenu collapsed={false} />)
  await waitFor(() => expect(puts).toEqual([{ name: 'Jamie', bio: 'Math' }]))
  unmount()

  const later = serverProfile({ name: 'Sam', bio: '' })
  render(<FocusAccountMenu collapsed={false} />)
  expect(await screen.findByRole('button', { name: 'Sam' })).toBeVisible()
  expect(JSON.parse(localStorage.getItem('deeptutor.local-profile.v1')!)).toEqual({
    name: 'Sam',
    bio: '',
    image: 'icon:moon:teal',
  })
  expect(later).toEqual([])
})

it('keeps the edits open when the server does not take them', async () => {
  serverProfile(null, false)
  render(<FocusAccountMenu collapsed={false} />)
  await open()
  fireEvent.click(item('My profile'))
  const name = screen.getByRole('textbox', { name: 'profileMenu.name' })
  fireEvent.change(name, { target: { value: 'Jamie' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Save failed')
  expect(name).toHaveValue('Jamie')
})

it('never substitutes local profile data for an authenticated user or offers admin actions to a learner', async () => {
  saveLocalProfile({ name: 'Local name', image: '', bio: '' })
  vi.mocked(fetchAuthStatus).mockResolvedValue({
    enabled: true,
    authenticated: true,
    username: 'Robin',
    preset: 'learner',
  })
  render(<FocusAccountMenu collapsed />)
  await open('Robin')
  expect(item('My profile')).toHaveAttribute('href', '/profile')
  expect(item('Sign out')).toBeVisible()
  expect(screen.queryByText('Local name')).toBeNull()
  expect(screen.queryByText('Admin')).toBeNull()
  expect(screen.queryByText('profileMenu.apps')).toBeNull()
  fireEvent.click(item('navigation.personalization'))
  expect(item('Learner profile')).toHaveAttribute('href', '/settings/learner-profile')
})

it('offers the existing admin route and lists only mounted extensions', async () => {
  vi.mocked(fetchAuthStatus).mockResolvedValue({
    enabled: true,
    authenticated: true,
    username: 'Alex',
    role: 'admin',
  })
  render(
    <FocusAccountMenu
      collapsed={false}
      personal={{
        id: 'personalization',
        label: 'Personal',
        icon: Puzzle,
        pages: [{ label: 'Skills', href: '/space/skills', icon: Puzzle }],
      }}
    />
  )
  await open('Alex')
  expect(item('Admin')).toHaveAttribute('href', '/admin/users')
  fireEvent.click(item('profileMenu.apps'))
  expect(item('Skills')).toHaveAttribute('href', '/space/skills')
  expect(screen.queryByText('MCP')).toBeNull()
  fireEvent.keyDown(item('Skills'), { key: 'Escape' })
  expect(item('My profile')).toBeVisible()
  fireEvent.keyDown(item('My profile'), { key: 'Escape' })
  expect(screen.getByRole('button', { name: 'Alex' })).toHaveFocus()
})

it('leaves the current theme intact when saving fails and allows retry', async () => {
  vi.mocked(applyExtensionPayload)
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce()
  render(<FocusAccountMenu collapsed={false} />)
  await open()
  fireEvent.click(item('Appearance System'))
  const dark = screen.getByRole('menuitemradio', { name: 'Dark' })
  fireEvent.click(dark)
  expect(await screen.findByRole('alert')).toHaveTextContent('Save failed')
  expect(getStoredThemePreference()).toBeNull()
  fireEvent.click(dark)
  await waitFor(() => expect(getStoredThemePreference()).toBe('dark'))
  expect(applyExtensionPayload).toHaveBeenCalledWith('ui', { theme: 'dark' })
  expect(screen.queryByRole('menu')).toBeNull()
})

it('keeps an independent reply language and changes layout without a second server write', async () => {
  const { writeStoredResponseLanguage } = await import('@/context/app-shell-storage')
  writeStoredResponseLanguage('ja')
  render(<FocusAccountMenu collapsed />)
  await open()
  fireEvent.click(item('Language language.english'))
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'language.chinese' }))
  await waitFor(() => expect(shell.setLanguage).toHaveBeenCalledWith('zh'))
  expect(applyExtensionPayload).toHaveBeenCalledWith('ui', { language: 'zh' })
  await open()
  fireEvent.click(item('profileMenu.help'))
  fireEvent.click(item('Interface layout layout.focus'))
  fireEvent.click(item('Interface layout'))
  expect(item('Documentation')).toBeVisible()
  fireEvent.click(item('Interface layout layout.focus'))
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'layout.classic' }))
  expect(localStorage.getItem(UI_LAYOUT_STORAGE_KEY)).toBe('classic')
  expect(applyExtensionPayload).toHaveBeenCalledTimes(1)
})

it('opens settings from the keyboard and closes the drawer', async () => {
  render(<FocusAccountMenu collapsed={false} />)
  await open()
  fireEvent.keyDown(window, { code: 'Comma', ctrlKey: true, metaKey: true })
  expect(shell.push).toHaveBeenCalledWith('/settings')
  expect(shell.close).toHaveBeenCalled()
  expect(screen.queryByRole('menu')).toBeNull()
})

it('does not expose browser-local details while auth is unavailable', async () => {
  saveLocalProfile({ name: 'Private name', image: '', bio: '' })
  vi.mocked(fetchAuthStatus).mockResolvedValue(null)
  render(<FocusAccountMenu collapsed />)
  await open('My profile')
  expect(screen.queryByRole('menuitem', { name: 'My profile' })).toBeNull()
  expect(screen.queryByText('Private name')).toBeNull()
  expect(screen.queryByText('Admin')).toBeNull()
})

it('opens the feedback form, or GitHub for a supervised learner', async () => {
  const { unmount } = render(<FocusAccountMenu collapsed={false} />)
  await open()
  fireEvent.click(item('profileMenu.feedback'))
  expect(screen.getByRole('dialog')).toBeVisible()
  expect(screen.queryByRole('menu')).toBeNull()
  unmount()

  vi.mocked(fetchAuthStatus).mockResolvedValue({
    enabled: true,
    authenticated: true,
    user_id: 'learner-1',
    username: 'Sam',
    preset: 'learner',
  })
  render(<FocusAccountMenu collapsed={false} />)
  await open('Sam')
  expect(item('profileMenu.feedback')).toHaveAttribute(
    'href',
    'https://github.com/HKUDS/DeepTutor/issues/new/choose'
  )
})
