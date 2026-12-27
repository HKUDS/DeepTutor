import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import AboutSettingsPage from '@/features/settings/sections/AboutSettingsSection'

vi.mock('react-i18next', () => {
  const t = (key: string) => key
  return { useTranslation: () => ({ t, i18n: { language: 'en' } }) }
})
vi.mock('@/features/settings/store/SettingsStore', () => ({
  useSettings: () => ({ applying: false, draftRevision: 0 }),
}))
vi.mock('@/features/settings/store/useStagedSettings', () => ({
  useStagedSettings: (_key: string, live: unknown) => [live, vi.fn()],
}))
vi.mock('@/lib/app-update', () => ({
  fetchAppUpdateStatus: async () => ({
    current_version: '1.7.7',
    check_enabled: false,
    installation: {
      mode: 'desktop',
      automatic_update: false,
      reason: 'To update, install the latest Open DeepTutor desktop package from GitHub Releases.',
      command: '',
    },
  }),
}))

it('links to desktop downloads even when release checks are disabled', async () => {
  render(<AboutSettingsPage />)
  expect(await screen.findByText('Desktop app')).toBeVisible()
  expect(screen.getByRole('link', { name: /Download desktop app/ })).toHaveAttribute(
    'href',
    'https://github.com/HKUDS/DeepTutor/releases/latest'
  )
  expect(screen.queryByText('Unknown installation')).not.toBeInTheDocument()
  expect(screen.queryByText(/pip install/)).not.toBeInTheDocument()
})
