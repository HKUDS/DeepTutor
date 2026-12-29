import React from 'react'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import LearningProgressSettingsSection from '@/features/settings/sections/LearningProgressSettingsSection'
import { showsSettings } from '@/lib/page-cover'

const mocks = vi.hoisted(() => ({ records: vi.fn(), materials: vi.fn() }))
vi.mock('@/lib/learning-records-api', () => ({ listLearningRecords: mocks.records }))
vi.mock('@/lib/reading-workspace-api', () => ({ listReadingLibraryMaterials: mocks.materials }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, vars?: Record<string, unknown>) =>
      key.replace(/{{(.*?)}}/g, (_, name) => String(vars?.[name] ?? name)),
    i18n: { language: 'en' },
  }),
}))

const progress = (material_id: string, value: number, updated_at: number) => ({
  material_id,
  latest_locator: 1,
  latest_percentage: 0,
  furthest_locator: 36,
  furthest_percentage: value,
  updated_at,
})

beforeEach(() => {
  mocks.records.mockReset()
  mocks.materials.mockReset()
  mocks.materials.mockResolvedValue({
    materials: [
      {
        material_id: 'paper',
        title: 'A paper',
        source_kind: 'file',
        render_mode: 'pdf',
        unit_count: 39,
        collections: [{ workspace_id: 'shelf', title: 'Shelf' }],
      },
    ],
  })
})

it('opens progress as a section of the settings window', () => {
  expect(showsSettings(['settings', 'progress'])).toBe(true)
})

it('orders materials by recency and names activities in plain words', async () => {
  mocks.records.mockResolvedValue({
    progress: [progress('old', 1, 1), progress('paper', 0.92, 3), progress('new', 0, 2)],
    activities: [
      { activity_id: 'a', material_id: 'paper', extension_id: 'guided_learning', action: 'guide', locator: 4, created_at: 1 },
      { activity_id: 'b', material_id: 'old', extension_id: 'plugin', action: 'custom', locator: 9, created_at: 2 },
    ],
  })
  render(<LearningProgressSettingsSection />)
  const link = await screen.findByRole('link', { name: 'A paper' })
  expect(link.getAttribute('href')).toContain('/learning/reading/shelf')
  expect(screen.getAllByRole('progressbar').map(bar => bar.getAttribute('aria-valuenow'))).toEqual(['92', '0', '100'])
  expect(screen.getByText(/Page 36 of 39/)).toBeVisible()
  expect(screen.getByText('Suggest what to explore next')).toBeVisible()
  expect(screen.getByText('custom')).toBeVisible()
  for (const label of ['Completed', 'In progress', 'Not started'])
    expect(within(screen.getByText(label).parentElement!).getByText('1')).toBeVisible()
})

it('recovers from a failed load', async () => {
  mocks.records.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ progress: [], activities: [] })
  render(<LearningProgressSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('No learning activity yet')).toBeVisible()
})
