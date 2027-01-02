import React, { useEffect } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

import { NumberRow } from '@/components/settings/NumberRow'
import ModelConfig from '@/features/settings/sections/models/ModelConfigSettingsSection'
import {
  SettingsProvider,
  defaultCatalog,
  useSettings,
  type Catalog,
} from '@/features/settings/store/SettingsStore'

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), access: { hideAdminOnly: false } }))
vi.mock('@/lib/api', () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('react-i18next', () => {
  const t = (key: string) => key
  return { useTranslation: () => ({ t, i18n: { language: 'en' } }) }
})
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({}) }))
vi.mock('@/lib/llm-options', () => ({
  invalidateLLMOptionsCache: vi.fn(),
  listLLMOptions: vi.fn(async () => ({ active: null, options: [] })),
}))
vi.mock('@/features/settings/navigation/SettingsAccessProvider', () => ({
  useSettingsAccess: () => mocks.access,
}))

let settings: ReturnType<typeof useSettings>
let live: Catalog
let parked: { catalog: Catalog; extensions: Record<string, unknown> } | null
let limits: Record<string, number>
let locked: string[]
let broken: Set<string>
let forbidden: Set<string>

const reply = (value: unknown, status = 200) => ({
  ok: status < 400,
  status,
  json: async () => value,
})
const account = (id: string, ...models: string[]) => ({
  id,
  name: id,
  binding: 'openai',
  api_key: '***',
  base_url: 'https://example.test/v1',
  api_version: '',
  models: models.map(model => ({ id: model, name: model, model })),
})
const puts = (path: string) =>
  mocks.fetch.mock.calls
    .filter(([url, init]) => url === path && init?.method === 'PUT')
    .map(([, init]) => JSON.parse(String(init.body)))

beforeEach(() => {
  mocks.access = { hideAdminOnly: false }
  live = defaultCatalog()
  live.services.llm = {
    active_profile_id: 'main',
    active_model_id: 'first',
    profiles: [account('main', 'first', 'second', 'third')],
  }
  parked = null
  limits = {
    llm_chat_max_retries: 2,
    llm_task_max_retries: 8,
    llm_stream_idle_timeout_seconds: 90,
    llm_connect_timeout_seconds: 60,
    llm_write_timeout_seconds: 60,
    llm_pool_timeout_seconds: 60,
    web_search_max_results: 5,
    imagegen_timeout_seconds: 300,
    videogen_timeout_seconds: 600,
  }
  locked = []
  broken = new Set()
  forbidden = new Set()
  mocks.fetch.mockReset()
  mocks.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    if (forbidden.has(url)) return reply({ detail: 'Admin access required' }, 403)
    if (broken.has(url)) return reply({ detail: 'down' }, 500)
    if (url === '/api/settings')
      return reply({
        catalog: live,
        ui: {
          theme: 'snow',
          language: 'en',
          response_language: 'en',
          chat_response_timeout: 180,
        },
      })
    if (url === '/api/settings/draft') {
      if (method === 'PUT') parked = body
      if (method === 'DELETE') parked = null
      return reply({ draft: parked })
    }
    if (url === '/api/settings/apply') {
      live = parked!.catalog
      parked = null
      return reply({ catalog: live })
    }
    if (url === '/api/settings/harness') {
      if (method === 'PUT') limits = { ...limits, ...body }
      return reply({
        settings: limits,
        bounds: Object.fromEntries(Object.keys(limits).map(name => [name, [0, 7200]])),
        locked,
      })
    }
    return reply({})
  })
})

function Capture() {
  const value = useSettings()
  useEffect(() => {
    settings = value
  }, [value])
  return null
}
async function show() {
  render(
    <SettingsProvider>
      <Capture />
      <ModelConfig />
    </SettingsProvider>
  )
  await waitFor(() => expect(settings.settingsLoading).toBe(false))
}
const number = (name: string) => screen.findByRole('spinbutton', { name })

it('saves only the limit that changed, with everything else on the page', async () => {
  await show()
  const wait = await number('settings.harness.imageWait')
  expect(wait).toHaveValue(300)
  fireEvent.change(wait, { target: { value: '900' } })
  fireEvent.change(screen.getByRole('combobox', { name: 'quickSetup.service.llm' }), {
    target: { value: 'llm:main:second' },
  })
  await waitFor(() => expect(settings.draftState).toBe('unsaved'))
  expect(puts('/api/settings/harness')).toEqual([])
  await act(() => settings.applyCatalog())
  expect(puts('/api/settings/harness')).toEqual([{ imagegen_timeout_seconds: 900 }])
  expect(live.services.llm.active_model_id).toBe('second')
  expect(wait).toHaveValue(900)
  expect(settings.draftState).toBe('clean')
})

it('returning a limit to its saved value leaves nothing to apply', async () => {
  await show()
  const retries = await number('settings.harness.chatRetries')
  fireEvent.change(retries, { target: { value: '4' } })
  await waitFor(() => expect(settings.draftState).toBe('unsaved'))
  fireEvent.change(retries, { target: { value: '2' } })
  await waitFor(() => expect(settings.draftState).toBe('clean'))
})

it('says why a limit set by the server cannot be changed', async () => {
  locked = ['llm_task_max_retries']
  await show()
  const retries = await number('settings.harness.taskRetries')
  expect(retries).toBeDisabled()
  expect(retries).toHaveAccessibleDescription('settings.harness.locked')
  expect(await number('settings.harness.chatRetries')).toBeEnabled()
})

it('edits the three waits of a connection request like the other limits', async () => {
  await show()
  expect(await number('settings.harness.connect')).toHaveValue(60)
  expect(await number('settings.harness.send')).toHaveValue(60)
  const wait = await number('settings.harness.connectionWait')
  expect(wait).toHaveValue(60)
  expect(wait).toHaveAccessibleDescription('settings.harness.connectionWaitHint')

  fireEvent.change(wait, { target: { value: '45' } })
  await waitFor(() => expect(settings.draftState).toBe('unsaved'))
  await act(() => settings.applyCatalog())
  expect(puts('/api/settings/harness')).toEqual([{ llm_pool_timeout_seconds: 45 }])
  expect(wait).toHaveValue(45)
})

it('shows ordinary users only the limit that is theirs', async () => {
  mocks.access = { hideAdminOnly: true }
  await show()
  expect(await number('settings.harness.reconnect')).toHaveValue(180)
  expect(screen.queryByRole('spinbutton', { name: 'settings.harness.chatRetries' })).toBeNull()
  expect(screen.queryByRole('spinbutton', { name: 'settings.harness.connect' })).toBeNull()
  expect(screen.queryByText('settings.modelConfig.features')).toBeNull()
  expect(mocks.fetch.mock.calls.some(([url]) => url === '/api/settings/harness')).toBe(false)
  expect(mocks.fetch.mock.calls.some(([url]) => url === '/api/capabilities/settings')).toBe(false)
})

it('treats an admin-only capabilities response as unavailable for this account', async () => {
  forbidden = new Set(['/api/capabilities/settings'])
  await show()
  expect(await number('settings.harness.reconnect')).toHaveValue(180)
  expect(screen.queryByText("Couldn't load capability settings")).toBeNull()
  expect(screen.queryByText('settings.modelConfig.features')).toBeNull()
  expect(settings.draftState).toBe('clean')
})

it('keeps the other settings usable when one part fails to load', async () => {
  broken = new Set(['/api/capabilities/settings', '/api/settings/harness'])
  await show()
  expect(await screen.findByText("Couldn't load capability settings")).toBeVisible()
  expect(await screen.findByText('Failed to load settings.')).toBeVisible()
  expect(screen.getByRole('combobox', { name: 'quickSetup.service.llm' })).toBeEnabled()
  broken = new Set()
  fireEvent.click(
    within(screen.getByText('Failed to load settings.')).getByRole('button', { name: 'Retry' })
  )
  expect(await number('settings.harness.chatRetries')).toHaveValue(2)
})

it('puts fallback models in the draft, in order, without the model in use', async () => {
  await show()
  fireEvent.click(await screen.findByRole('button', { name: 'Add fallback' }))
  const rows = () => screen.getAllByRole('combobox', { name: /^Fallback/ })
  expect(within(rows()[0]).queryByRole('option', { name: /first/ })).toBeNull()
  const pick = (row: number, model: string) => {
    const option = within(rows()[row]).getByRole('option', { name: new RegExp(model) })
    fireEvent.change(rows()[row], { target: { value: (option as HTMLOptionElement).value } })
  }
  // A row without a model is not a choice yet.
  expect(settings.draft.services.llm.fallbacks ?? []).toEqual([])
  pick(0, 'third')
  fireEvent.click(screen.getByRole('button', { name: 'Add fallback' }))
  pick(1, 'second')
  fireEvent.click(screen.getAllByRole('button', { name: 'Move up' })[1])
  expect(settings.draft.services.llm.fallbacks).toEqual([
    { profile_id: 'main', model_id: 'second' },
    { profile_id: 'main', model_id: 'third' },
  ])
  await act(() => settings.applyCatalog())
  expect(live.services.llm.fallbacks).toHaveLength(2)
})

it('offers no fallbacks while there is only one chat model', async () => {
  live.services.llm.profiles = [account('main', 'first')]
  await show()
  await number('settings.harness.chatRetries')
  expect(screen.queryByRole('button', { name: 'Add fallback' })).toBeNull()
})

it('leads to the page that adds a model where a service has none', async () => {
  await show()
  const row = (await screen.findByText('quickSetup.service.imagegenHint')).closest(
    'div'
  )!.parentElement!
  expect(within(row).getByRole('link', { name: 'Add model' })).toHaveAttribute(
    'href',
    expect.stringContaining('service=imagegen')
  )
})

it('warns before another embedding model takes over', async () => {
  live.services.embedding = {
    active_profile_id: 'vectors',
    active_model_id: 'small',
    profiles: [account('vectors', 'small', 'large')],
  }
  await show()
  expect(screen.queryByText('quickSetup.model.embeddingSwitch')).toBeNull()
  fireEvent.change(await screen.findByRole('combobox', { name: 'quickSetup.service.embedding' }), {
    target: { value: 'embedding:vectors:large' },
  })
  expect(await screen.findByText('quickSetup.model.embeddingSwitch')).toBeVisible()
})

it('reports a number only once it is within range', () => {
  const onChange = vi.fn()
  render(<NumberRow label="Wait" value={60} onChange={onChange} min={30} max={600} />)
  const input = screen.getByRole('spinbutton', { name: 'Wait' })
  fireEvent.change(input, { target: { value: '1' } })
  expect(input).toHaveValue(1)
  expect(onChange).not.toHaveBeenCalled()
  fireEvent.change(input, { target: { value: '120' } })
  expect(onChange).toHaveBeenLastCalledWith(120)
  fireEvent.change(input, { target: { value: '9000' } })
  fireEvent.blur(input)
  expect(onChange).toHaveBeenLastCalledWith(600)
  fireEvent.change(input, { target: { value: '' } })
  onChange.mockClear()
  fireEvent.blur(input)
  expect(onChange).not.toHaveBeenCalled()
  expect(input).toHaveValue(60)
})
