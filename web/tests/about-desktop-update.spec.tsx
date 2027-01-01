import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import AboutSettingsPage from '@/features/settings/sections/AboutSettingsSection'

const access = vi.hoisted(() => ({ showLearnerOnly: false }))
vi.mock('@/features/settings/navigation/SettingsAccessProvider', () => ({
  useSettingsAccess: () => access,
}))
vi.mock('@/components/feedback/FeedbackDialog', () => ({
  FeedbackDialog: () => <div role="dialog" />,
}))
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

it('opens the feedback form, or GitHub for a supervised learner', async () => {
  const { unmount } = render(<AboutSettingsPage />)
  fireEvent.click(await screen.findByRole('button', { name: /profileMenu.feedback/ }))
  expect(screen.getByRole('dialog')).toBeVisible()
  unmount()

  access.showLearnerOnly = true
  render(<AboutSettingsPage />)
  expect(await screen.findByRole('link', { name: /profileMenu.feedback/ })).toHaveAttribute(
    'href',
    'https://github.com/HKUDS/DeepTutor/issues/new/choose'
  )
})
