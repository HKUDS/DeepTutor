import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import DataMigrationSettingsSection from '@/features/settings/sections/DataMigrationSettingsSection'

const fixture = vi.hoisted(() => ({
  access: { resolved: true, hideAdminOnly: true, showLearnerOnly: false, showGuardianOnly: true, showDataMigration: true },
  fetch: vi.fn(),
}))

vi.mock('@/features/settings/navigation/SettingsAccessProvider', () => ({ useSettingsAccess: () => fixture.access }))
vi.mock('@/hooks/useChatWorkspaces', () => ({ useChatWorkspaces: () => ({ workspaces: [] }) }))
vi.mock('@/lib/workspace-scope', () => ({ activeWorkspaceId: () => '' }))
vi.mock('@/lib/api', () => ({ apiFetch: fixture.fetch, apiUrl: (url: string) => url }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }) }))

beforeEach(() => {
  fixture.access.hideAdminOnly = true
  fixture.fetch.mockImplementation(async (url: string) => ({
    ok: true,
    json: async () => url.includes('/discover?') ? {
      features: [
        { feature: 'chat', path: '/private/chat', files: 1, bytes: 512, sessions: 1, error: '' },
        { feature: 'book', path: '', files: 1, bytes: 512, error: '' },
      ],
      historical: [{ path: '' }, { path: '/private/archive' }, { path: '' }],
      session_backend: 'sqlite',
    } : {
      operations: [{ id: 'one', status: 'completed', created_at: '2026-12-22T00:00:00Z', recovery_path: '/private/recovery' }],
    },
  }))
})
afterEach(cleanup)

it('keeps logical migration and archive export available without exposing storage paths to ordinary users', async () => {
  render(<DataMigrationSettingsSection />)
  const conversation = await screen.findByRole('checkbox', { name: /Conversations/ })
  await screen.findByText('Recent operations')
  expect(screen.queryByText('/private/chat')).toBeNull()
  expect(screen.queryByText('/private/archive')).toBeNull()
  expect(screen.queryByText(/\/private\/recovery/)).toBeNull()
  fireEvent.click(conversation)
  expect(screen.getByRole('button', { name: 'Preview migration' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Export selected data' })).toBeEnabled()
  const historical = screen.getByText('Additional historical data (3)')
  fireEvent.click(historical)
  const historicalSection = historical.closest('details')!
  expect(within(historicalSection).getByLabelText('Include in export')).toBeEnabled()
  expect(historicalSection.querySelectorAll('p')).toHaveLength(1)
})

it('shows available storage paths for administrators while omitting blank historical rows', async () => {
  fixture.access.hideAdminOnly = false
  render(<DataMigrationSettingsSection />)
  expect(await screen.findByText('/private/chat')).toBeVisible()
  expect(await screen.findByText(/\/private\/recovery/)).toBeVisible()
  const historical = screen.getByText('Additional historical data (3)')
  const historicalSection = historical.closest('details')!
  expect(within(historicalSection).getByText('/private/archive')).toBeInTheDocument()
  expect(historicalSection.querySelectorAll('p')).toHaveLength(2)
})
