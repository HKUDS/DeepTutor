import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ToolsSettingsPage from '@/features/settings/sections/ToolsSettingsSection'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/features/settings/store/SettingsStore', () => ({
  useSettings: () => ({ language: 'en', draftRevision: 0 }),
}))
vi.mock('@/features/settings/store/useStagedSettings', () => ({
  useStagedSettings: (_key: string, value: unknown) => [value, vi.fn()],
}))
vi.mock('@/components/settings/shared', () => ({
  SettingsPageHeader: () => null,
}))
vi.mock('@/shared/ui/Tooltip', () => ({
  default: ({ children }: { children: React.ReactNode }) => children,
}))
vi.mock('@/lib/api', () => ({
  apiUrl: (path: string) => path,
  apiFetch: vi.fn(async () => ({
    ok: true,
    json: async () => ({
      enabled_optional_tools: ['brainstorm'],
      tools: [
        {
          name: 'brainstorm',
          description: 'Generate ideas',
          parameters: [],
          hints: {
            en: {
              short_description: 'Generate ideas',
              when_to_use: '',
              input_format: '',
              guideline: '',
              note: '',
              phase: '',
              aliases: [],
            },
          },
          aliases: [],
          toggleable: true,
          enabled: true,
          available: true,
        },
      ],
    }),
  })),
}))

it('names each tool switch after its tool and uses a visible active fill', async () => {
  render(<ToolsSettingsPage />)
  const toggle = await screen.findByRole('switch', { name: 'brainstorm · On' })
  expect(toggle).toHaveAttribute('aria-checked', 'true')
  expect(toggle.className).toContain('bg-[var(--primary)]')
  expect(toggle.className).not.toContain('bg-[var(--primary)]/70')
})
