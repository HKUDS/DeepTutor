import React from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import UsageSettingsSection from '@/features/settings/sections/UsageSettingsSection'
import UsageActivity from '@/features/settings/components/UsageActivity'
import {
  activityCalendar,
  countedServices,
  serviceAmounts,
  usageYear,
  type ServiceUsage,
  type UsageStatistics,
} from '@/lib/usage-statistics'
const mocks = vi.hoisted(() => ({ fetch: vi.fn(), push: vi.fn(), search: 'year=2024' }))
vi.mock('@/lib/usage-statistics', async original => ({
  ...(await original<object>()),
  fetchUsageStatistics: mocks.fetch,
}))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push }),
  useSearchParams: () => new URLSearchParams(mocks.search),
}))
vi.mock('@/components/settings/shared', () => ({
  SettingsPageHeader: ({ title }: { title: string }) => <h1>{title}</h1>,
}))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, vars?: Record<string, unknown>) =>
      key.replace(/{{(.*?)}}/g, (_, k) => String(vars?.[k] ?? k)),
    i18n: { language: 'en' },
  }),
}))
const MEASURED = [
  'embedding',
  'web_search',
  'imagegen',
  'videogen',
  'tts',
  'stt',
  'moderation',
  'vector_store',
]
const row = (service: string, extra: Partial<ServiceUsage> = {}): ServiceUsage => ({
  service,
  provider: 'openai',
  model: 'text-embedding-3-small',
  billing: 'api',
  calls: 0,
  failed_calls: 0,
  duration_seconds: 0,
  units: {},
  ...extra,
})
const day = { date: '2024-02-29', turns: 3, total_calls: 5, total_tokens: 200, tracked_turns: 3 }
const totals = {
  total_tokens: 200,
  prompt_tokens: 180,
  completion_tokens: 20,
  total_calls: 5,
  cache_read_input_tokens: 90,
  cache_creation_input_tokens: 0,
  cache_input_tokens: 180,
  cache_reported_calls: 5,
  cache_hit_rate: 0.5,
  ttft_seconds: 1.2,
  tokens_per_second: 40,
  duration_seconds: 8,
  estimated_calls: 0,
}
const data: UsageStatistics = {
  year: 2024,
  timezone: 'UTC',
  totals,
  days: activityCalendar([day], 2024).dates,
  models: [{ ...totals, provider: 'zhipu', model: 'glm-test' }],
  active_days: 1,
  sessions: 1,
  turns: 3,
  tracked_turns: 3,
  updated_at: 1709164800,
  services: [],
  measured_services: MEASURED,
}
beforeEach(() => {
  mocks.search = 'year=2024'
  mocks.fetch.mockReset()
  mocks.push.mockReset()
})
it('names what a service used without a plural form for every count', () => {
  const label = (unit: string) => unit.toUpperCase()
  expect(serviceAmounts({ tokens: 5120, items: 40, images: 0 }, 'en-US', label)).toEqual([
    'TOKENS 5,120',
    'ITEMS 40',
  ])
  expect(serviceAmounts({ characters: 23456 }, 'en-US', label)).toEqual(['CHARACTERS 23.5K'])
  expect(serviceAmounts({ images: 1, bytes: 2_097_152, videos: 3 }, 'en-US', label)).toEqual([
    'IMAGES 1',
    'VIDEOS 3',
    '2.0 MB',
  ])
  expect(serviceAmounts({ bytes: 512 }, 'de-DE', label)).toEqual(['1 KB'])
  expect(serviceAmounts({ bytes: 1536 }, 'de-DE', label)).toEqual(['2 KB'])
  expect(serviceAmounts({}, 'en-US', label)).toEqual([])
  // A unit this page does not show is left out.
  expect(serviceAmounts({ seconds: 1.6 }, 'en-US', label)).toEqual([])
  expect(countedServices(['embedding', 'web_search', 'tts'], 'en', id => id)).toBe(
    'embedding, web_search, and tts'
  )
  expect(countedServices(['embedding', 'carrier_pigeon'], 'en', id => id)).toBe(
    'embedding and carrier_pigeon'
  )
  expect(countedServices(['embedding'], 'zh', id => id)).toBe('embedding')
  expect(countedServices([], 'en', id => id)).toBe('')
})
it('lists the calls paid for without being model calls and says what is counted', async () => {
  mocks.fetch.mockResolvedValue({
    ...data,
    services: [
      row('embedding', {
        units: { tokens: 5120, items: 40 },
        calls: 12,
        failed_calls: 1,
        duration_seconds: 4.25,
      }),
      row('web_search', {
        provider: 'duckduckgo',
        model: '',
        billing: 'free',
        calls: 3,
        duration_seconds: 0.5,
      }),
      row('tts', {
        provider: 'vllm',
        model: 'tts-1',
        billing: 'local',
        calls: 2,
        units: { characters: 900 },
      }),
    ],
  })
  render(<UsageSettingsSection />)
  const table = await screen.findByRole('region', { name: 'settings.usage.services' })
  expect(await within(table).findByText('settings.usage.service.embedding')).toBeVisible()
  expect(within(table).getByText('openai · text-embedding-3-small')).toBeVisible()
  expect(within(table).getByText('duckduckgo', { exact: true })).toBeVisible() // no model of its own
  expect(within(table).getAllByText('settings.usage.billing.api')).toHaveLength(1)
  expect(within(table).getByText('settings.usage.billing.free')).toBeVisible()
  expect(within(table).getByText('12')).toBeVisible()
  expect(within(table).getByText('(settings.usage.failed)')).toBeVisible()
  expect(
    within(table).getByText('settings.usage.unit.tokens 5,120 · settings.usage.unit.items 40')
  ).toBeVisible()
  expect(within(table).getByText('4.3 s')).toBeVisible()
  // The note that these are local measurements, not the provider's bill.
  expect(screen.getByText('settings.usage.measuredNote')).toBeVisible()
})
it('says there were no other metered calls, and still what the page counts', async () => {
  mocks.fetch.mockResolvedValue({
    ...data,
    services: [],
    measured_services: ['embedding'],
  })
  render(<UsageSettingsSection />)
  expect(await screen.findByText('settings.usage.servicesEmpty')).toBeVisible()
  expect(screen.getByText('settings.usage.measuredNote')).toBeVisible()
})
it('builds a Monday-first leap-year calendar without losing days', () => {
  const calendar = activityCalendar([day], 2024)
  expect(calendar.offset).toBe(0)
  expect(calendar.dates).toHaveLength(366)
  expect(calendar.weeks.flat().filter(Boolean)).toHaveLength(366)
  expect(calendar.dates.find(value => value.date === '2024-02-29')?.turns).toBe(3)
  expect(usageYear('nonsense', 2026)).toBe(2026)
  expect(usageYear('2027', 2026)).toBe(2026)
})
it('supports day selection and keyboard movement across weeks', () => {
  render(<UsageActivity days={data.days} year={2024} activeDays={1} turns={3} />)
  const leap = screen.getByRole('button', { name: /2024-02-29 · 3 activities/ })
  fireEvent.click(leap)
  expect(leap).toHaveAttribute('aria-pressed', 'true')
  fireEvent.keyDown(leap, { key: 'ArrowRight' })
  expect(screen.getByRole('button', { name: /2024-03-07/ })).toHaveFocus()
})
it('loads yearly totals and persists navigation in the URL', async () => {
  mocks.fetch.mockResolvedValue(data)
  render(<UsageSettingsSection />)
  expect(await screen.findByText('glm-test')).toBeVisible()
  expect(screen.getAllByText('50.0%')).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: 'Previous year' }))
  expect(mocks.push).toHaveBeenCalledWith('/settings/usage?year=2023', { scroll: false })
})
it('shows errors and retries instead of presenting failure as zero usage', async () => {
  mocks.fetch.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(data)
  render(<UsageSettingsSection />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load usage statistics.')
  expect(screen.getByRole('alert')).toHaveTextContent('offline')
  expect(screen.queryByText('No recorded model usage for this year.')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('glm-test')).toBeVisible()
})
it('discards a late response after the requested year changes', async () => {
  let finish: (data: UsageStatistics) => void = () => {}
  mocks.fetch
    .mockImplementationOnce(
      () =>
        new Promise(resolve => {
          finish = resolve
        })
    )
    .mockResolvedValue({ ...data, year: 2023, models: [] })
  const view = render(<UsageSettingsSection />)
  mocks.search = 'year=2023'
  view.rerender(<UsageSettingsSection />)
  expect(await screen.findByText('No recorded model usage for this year.')).toBeVisible()
  finish(data)
  await waitFor(() => expect(screen.queryByText('glm-test')).toBeNull())
})

it('shows recovered model rows and retains unrecoverable history outside the model table', async () => {
  mocks.fetch.mockResolvedValue({
    ...data,
    models: [...data.models, { ...totals, model: '', provider: '' }],
  })
  render(<UsageSettingsSection />)
  expect(await screen.findByText('glm-test')).toBeVisible()
  expect(screen.queryByText('Model not recorded')).toBeNull()
  expect(screen.getByText('Historical usage without recoverable model details')).toBeVisible()
  expect(screen.getByText('200 tokens')).toBeVisible()
})
