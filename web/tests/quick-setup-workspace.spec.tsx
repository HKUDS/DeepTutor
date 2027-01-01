import React, { useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { QuickModelSetupWorkspace } from '@/components/settings/QuickModelSetupWorkspace'
import type {
  Catalog,
  ConnectionTarget,
  ProviderOption,
  ServiceName,
} from '@/lib/model-catalog-types'
import { stageRegistryAction, type RegistryEdit } from '@/lib/provider-registry'

const mocks = vi.hoisted(() => ({
  settings: {} as Record<string, unknown>,
  fetch: vi.fn(),
  save: vi.fn(),
}))

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: 'zh', language: 'zh' },
  }),
}))
vi.mock('@/shared/api/client', async original => ({
  ...(await original<object>()),
  apiUrl: (s: string) => s,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}))
vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
  apiUrl: (path: string) => path,
}))
vi.mock('@/features/settings/store/SettingsStore', () => ({ useSettings: () => mocks.settings }))
vi.mock('@/components/settings/CodexOAuthCard', () => ({
  CodexOAuthCard: () => <div>Codex sign-in</div>,
}))

const SERVICES: ServiceName[] = [
  'llm',
  'task',
  'embedding',
  'search',
  'tts',
  'stt',
  'imagegen',
  'videogen',
]

function emptyCatalog(): Catalog {
  return {
    version: 1,
    connections: [],
    services: Object.fromEntries(
      SERVICES.map(service => [
        service,
        { active_profile_id: null, active_model_id: null, profiles: [] },
      ])
    ) as unknown as Catalog['services'],
  }
}

const option = (
  value: string,
  label: string,
  extra: Partial<ProviderOption> = {}
): ProviderOption => ({
  value,
  label,
  base_url: `https://api.${value}.test/v1`,
  requires_api_key: true,
  ...extra,
})
const PROVIDERS = {
  llm: [
    option('deepseek', 'DeepSeek'),
    option('siliconflow', 'SiliconFlow'),
    option('deeptutor', 'DeepTutor'),
    option('minimax', 'MiniMax', { base_url: 'https://api.minimax.io/v1' }),
    option('openai_codex', 'OpenAI Codex', { auth_mode: 'oauth', requires_api_key: false }),
    option('openai_chatgpt_plan', 'ChatGPT Plan', { auth_mode: 'oauth', requires_api_key: false }),
    { value: 'custom', label: 'Custom', base_url: '' },
  ],
  task: [],
  embedding: [
    option('siliconflow', 'SiliconFlow', { models: ['BAAI/bge-m3'], default_model: 'BAAI/bge-m3' }),
  ],
  search: [
    option('tavily', 'Tavily', { base_url: '', requires_base_url: false }),
    option('deepseek', 'DeepSeek', { base_url: '', requires_base_url: false }),
  ],
  tts: [option('siliconflow', 'SiliconFlow')],
  stt: [],
  imagegen: [],
  videogen: [],
} as unknown as Record<ServiceName, ProviderOption[]>
const TARGETS: ConnectionTarget[] = [
  {
    provider: 'siliconflow',
    label: 'SiliconFlow',
    default_base_url: 'https://api.siliconflow.test/v1',
    services: {
      embedding: {
        provider: 'siliconflow',
        base_url: 'https://api.siliconflow.test/v1/embeddings',
      },
    },
  },
] as unknown as ConnectionTarget[]

/** Saves the way the server does, so a step sees what the one before it stored. */
function applyEdit(catalog: Catalog, edit: RegistryEdit): Catalog {
  const next = structuredClone(catalog)
  if (edit.kind === 'provider' && !edit.delete) {
    const id = edit.ref!.connection_id
    const known = next.connections!.find(item => item.id === id)
    if (known) Object.assign(known, edit.fields)
    else
      next.connections!.push({ id, ...edit.fields } as NonNullable<Catalog['connections']>[number])
  } else stageRegistryAction(next, edit)
  return next
}

function Harness({
  initial = emptyCatalog(),
  editable = true,
}: {
  initial?: Catalog
  editable?: boolean
}) {
  const [catalog, setCatalog] = useState(initial)
  // The mocked hook has to see this render's catalog.
  // eslint-disable-next-line react-hooks/immutability
  mocks.settings = {
    catalog,
    draft: catalog,
    providers: PROVIDERS,
    connectionTargets: TARGETS,
    catalogEditable: editable,
    settingsLoading: false,
    applying: false,
    saveRegistry: async (edit: RegistryEdit) => {
      mocks.save(edit)
      setCatalog(current => applyEdit(current, edit))
      return true
    },
  }
  return <QuickModelSetupWorkspace />
}

const answers = (payload: unknown) =>
  mocks.fetch.mockResolvedValue({ ok: true, status: 200, json: async () => payload })
const saved = () => mocks.settings.catalog as Catalog
const probed = () => JSON.parse(mocks.fetch.mock.calls.at(-1)![1].body as string)
const pick = (name: string | RegExp) =>
  fireEvent.click(
    within(screen.getByRole('group', { name: 'Provider type' })).getByRole('button', { name })
  )
const enterKey = (key: string) =>
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: key } })
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

beforeEach(() => {
  mocks.fetch.mockReset()
  mocks.save.mockReset()
  window.history.replaceState(null, '', '/settings/quick-setup')
})

it('tells everyone but administrators that providers are managed for them', () => {
  render(<Harness editable={false} />)
  expect(screen.getByText('Only administrators can manage providers.')).toBeTruthy()
  expect(screen.queryByRole('group', { name: 'Provider type' })).toBeNull()
})

it('goes from a key to a working chat model, then on to the other services', async () => {
  answers({
    status: 'connected',
    models: [
      { id: 'Qwen/Qwen3-32B', services: ['llm'], context_window: 32768 },
      { id: 'BAAI/bge-m3', services: ['embedding'] },
    ],
  })
  render(<Harness />)
  pick(/SiliconFlow/)
  enterKey(' sk-test ')
  press('quickSetup.connect.checkAndContinue')

  const chat = await screen.findByRole('region', { name: 'quickSetup.service.llm' })
  expect(saved().connections).toEqual([
    expect.objectContaining({ provider: 'siliconflow', api_key: 'sk-test', source_service: 'llm' }),
  ])
  expect(within(chat).queryByText('BAAI/bge-m3')).toBeNull()
  expect(within(chat).getByRole('checkbox', { name: /Qwen\/Qwen3-32B/ })).toBeChecked()
  press('quickSetup.model.saveAndContinue')

  const embedding = await screen.findByRole('region', { name: 'quickSetup.service.embedding' })
  const llm = saved().services.llm
  expect(llm.profiles[0].models[0]).toMatchObject({
    model: 'Qwen/Qwen3-32B',
    context_window: '32768',
  })
  expect([llm.active_profile_id, llm.active_model_id]).toEqual([
    llm.profiles[0].id,
    llm.profiles[0].models[0].id,
  ])
  // Background tasks follow the first chat model.
  expect(saved().services.task.mode).toBe('inherit')

  expect(within(embedding).getByRole('checkbox', { name: /BAAI\/bge-m3/ })).toBeChecked()
  press('quickSetup.model.saveAndContinue')
  // This vendor has no search, so the ones that do step in.
  await screen.findByText('quickSetup.pick.notOffered')
  expect(saved().services.embedding.profiles[0].models[0].provider_ref).toMatchObject({
    binding: 'siliconflow',
  })
  pick(/Tavily/)
  enterKey('tvly-test')
  answers({ status: 'connected', models: [] })
  press('quickSetup.connect.checkAndContinue')
  await screen.findByRole('region', { name: 'quickSetup.service.search' })
  press('quickSetup.model.saveAndContinue')

  // Back to the account the walk-through started with.
  await screen.findByRole('region', { name: 'quickSetup.service.tts' })
  expect(saved().services.search.profiles).toHaveLength(1)
  press('Skip')
  await screen.findByText('quickSetup.pick.notOffered')
  for (let left = 0; left < 3; left += 1) press('Skip')
  expect(await screen.findByText('quickSetup.home.finished')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'quickSetup.action.startChat' })).toHaveAttribute(
    'href',
    '/chat'
  )
})

it('recognises a pasted key and sends it only to the vendor it belongs to', async () => {
  answers({ status: 'connected', models: [{ id: 'kimi-k3-1-pro', services: ['llm'] }] })
  render(<Harness />)
  pick(/DeepSeek/)
  enterKey('sk-dt-secret')
  expect(await screen.findByRole('heading', { name: 'DeepTutor' })).toBeTruthy()
  expect(screen.getByLabelText('API key')).toHaveValue('sk-dt-secret')
  expect(mocks.fetch).not.toHaveBeenCalled()
  press('quickSetup.connect.checkAndContinue')
  await waitFor(() => expect(mocks.fetch).toHaveBeenCalled())
  expect(probed()).toMatchObject({ binding: 'deeptutor', api_key: 'sk-dt-secret' })
  await screen.findByRole('region', { name: 'quickSetup.service.llm' })
})

it('points the key link, the check and the saved address at the chosen region, and drops the other key', async () => {
  answers({ status: 'connected', models: [] })
  render(<Harness />)
  pick(/MiniMax/)
  const link = () =>
    screen.getByRole('link', { name: 'quickSetup.step2.getKeyLink' }).getAttribute('href')
  expect(link()).toContain('platform.minimaxi.com')
  enterKey('china-key')
  press('quickSetup.region.minimax.cn')
  expect(screen.getByLabelText('API key')).toHaveValue('china-key')
  press('quickSetup.region.minimax.global')
  expect(screen.getByLabelText('API key')).toHaveValue('')
  expect(link()).toContain('platform.minimax.io')
  press('quickSetup.connect.checkAndContinue')
  expect(screen.getByText('quickSetup.connect.missingKey')).toBeTruthy()
  expect(mocks.fetch).not.toHaveBeenCalled()
  enterKey('global-key')
  press('quickSetup.connect.checkAndContinue')
  await waitFor(() => expect(mocks.fetch).toHaveBeenCalled())
  expect(probed()).toMatchObject({ base_url: 'https://api.minimax.io/v1', api_key: 'global-key' })
  await waitFor(() => expect(saved().connections).toHaveLength(1))
})

it('keeps a failed key on screen and saves it only on request', async () => {
  answers({ status: 'auth_error', models: [] })
  render(<Harness />)
  pick(/DeepSeek/)
  enterKey('sk-wrong')
  press('quickSetup.connect.checkAndContinue')
  await screen.findByText(/The provider rejected these credentials/)
  expect(mocks.save).not.toHaveBeenCalled()
  expect(screen.getByLabelText('API key')).toHaveValue('sk-wrong')
  press('quickSetup.connect.saveAnyway')
  await screen.findByRole('region', { name: 'quickSetup.service.llm' })
  expect(saved().connections![0].discovery).toMatchObject({ status: 'auth_error' })
  // The reason is shown again instead of asking the provider a second time.
  expect(screen.getByText(/The provider rejected these credentials/)).toBeTruthy()
  expect(mocks.fetch).toHaveBeenCalledTimes(1)
})

it('accepts a relay that lists no models and takes the model ID by hand', async () => {
  answers({ status: 'unavailable', models: [], http_status: 404 })
  render(<Harness />)
  pick(/Custom/)
  press('quickSetup.connect.checkAndContinue')
  expect(screen.getByText('quickSetup.connect.missingName')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('settings.providerServices.name'), {
    target: { value: 'My relay' },
  })
  fireEvent.change(screen.getByLabelText('Provider URL'), {
    target: { value: 'https://relay.example.com/v1' },
  })
  press('quickSetup.connect.checkAndContinue')
  await screen.findByRole('region', { name: 'quickSetup.service.llm' })
  fireEvent.change(screen.getByLabelText('settings.modelChoice.manual'), {
    target: { value: 'my-model' },
  })
  press('Add')
  press('quickSetup.model.saveAndContinue')
  await waitFor(() => expect(saved().services.llm.profiles).toHaveLength(1))
  expect(saved().services.llm.profiles[0].models[0].model).toBe('my-model')
  expect(saved().connections![0]).toMatchObject({
    name: 'My relay',
    base_url: 'https://relay.example.com/v1',
  })
  await screen.findByText('quickSetup.pick.notOffered')
})

it('discards a check that is still running when the key changes', async () => {
  let finish!: (value: unknown) => void
  mocks.fetch.mockImplementationOnce(() => new Promise(resolve => (finish = resolve)))
  render(<Harness />)
  pick(/DeepSeek/)
  enterKey('sk-old')
  press('quickSetup.connect.checkAndContinue')
  enterKey('sk-new')
  await act(async () =>
    finish({ ok: true, json: async () => ({ status: 'connected', models: [{ id: 'stale' }] }) })
  )
  expect(mocks.fetch.mock.calls[0][1].signal.aborted).toBe(true)
  expect(mocks.save).not.toHaveBeenCalled()
  expect(screen.getByLabelText('API key')).toHaveValue('sk-new')
  expect(screen.getByRole('button', { name: 'quickSetup.connect.checkAndContinue' })).toBeEnabled()
})

function configured(): Catalog {
  const catalog = emptyCatalog()
  catalog.connections = [
    {
      id: 'saved',
      name: 'My DeepSeek',
      provider: 'deepseek',
      source_service: 'llm',
      api_key: '***',
      base_url: '',
      api_version: '',
      discovery: {
        status: 'connected',
        models: [
          { id: 'chat-a', services: ['llm'] },
          { id: 'chat-b', services: ['llm'] },
        ],
      },
    },
  ]
  stageRegistryAction(catalog, {
    kind: 'model',
    service: 'llm',
    profile_id: 'p1',
    models: [
      {
        id: 'm1',
        name: 'chat-a',
        model: 'chat-a',
        provider_ref: { connection_id: 'saved', binding: 'deepseek' },
      },
    ],
  })
  return catalog
}

it('opens on what is set up and reuses a saved account for another service', async () => {
  render(<Harness initial={configured()} />)
  expect(screen.getByText('quickSetup.home.ready')).toBeTruthy()
  expect(screen.getByRole('link', { name: /quickSetup.home.manage.*service.llm/ })).toHaveAttribute(
    'href',
    '/settings/llm'
  )
  fireEvent.click(screen.getByRole('button', { name: /Configure.*service.search/ }))
  // Search-only vendors show up here, and the saved account needs no new key.
  expect(
    within(screen.getByRole('group', { name: 'Provider type' })).getByRole('button', {
      name: /Tavily/,
    })
  ).toBeTruthy()
  press('My DeepSeek')
  await screen.findByRole('region', { name: 'quickSetup.service.search' })
  press('quickSetup.model.saveAndFinish')
  expect(await screen.findByText('quickSetup.home.finished')).toBeTruthy()
  expect(saved().connections).toHaveLength(1)
  expect(saved().services.search.profiles[0].provider_ref).toMatchObject({
    connection_id: 'saved',
    binding: 'deepseek',
  })
})

it('adds a model without changing the default until asked to', async () => {
  render(<Harness initial={configured()} />)
  fireEvent.click(screen.getByRole('button', { name: /quickSetup.home.chooseModels/ }))
  await screen.findByRole('region', { name: 'quickSetup.service.llm' })
  expect(screen.getByRole('checkbox', { name: 'chat-a' })).toBeDisabled()
  fireEvent.click(screen.getByRole('checkbox', { name: 'chat-b' }))
  press('quickSetup.model.saveAndContinue')
  await waitFor(() => expect(saved().services.llm.profiles[0].models).toHaveLength(2))
  expect(saved().services.llm.active_model_id).toBe('m1')
  expect(mocks.save).not.toHaveBeenCalledWith(expect.objectContaining({ kind: 'task_choice' }))
})

it('names the models that go with a provider before removing both', async () => {
  render(<Harness initial={configured()} />)
  fireEvent.click(screen.getByRole('button', { name: /Remove provider · / }))
  const confirm = screen.getByRole('alertdialog')
  expect(within(confirm).getByText('chat-a')).toBeTruthy()
  expect(mocks.save).not.toHaveBeenCalled()
  fireEvent.click(within(confirm).getByRole('button', { name: 'Remove provider' }))
  await waitFor(() => expect(saved().connections).toHaveLength(0))
  expect(saved().services.llm).toMatchObject({ profiles: [], active_profile_id: null })
})

it('opens the state a link or a refresh names', async () => {
  window.history.replaceState(null, '', '/settings/quick-setup?provider=connection%3Asaved')
  const view = render(<Harness initial={configured()} />)
  expect(await screen.findByRole('heading', { name: /My DeepSeek/ })).toBeTruthy()
  expect(screen.getByLabelText('API key')).toHaveValue('***')
  view.unmount()
  window.history.replaceState(null, '', '/settings/quick-setup?add=1&vendor=siliconflow')
  render(<Harness initial={configured()} />)
  expect(await screen.findByRole('heading', { name: /SiliconFlow/ })).toBeTruthy()
})

it('signs in to Codex instead of asking for a key', async () => {
  render(<Harness />)
  pick(/OpenAI Codex/)
  expect(await screen.findByText('Codex sign-in')).toBeTruthy()
  expect(screen.queryByLabelText('API key')).toBeNull()
  expect(screen.queryByRole('button', { name: 'quickSetup.connect.checkAndContinue' })).toBeNull()
})

it('opens the ChatGPT account card from its quick setup link without an API key', async () => {
  window.history.replaceState(null, '', '/settings/quick-setup?add=1&vendor=openai_chatgpt_plan')
  answers({ connected: true, sharing: true, active_account_id: 'account', accounts: [] })
  render(<Harness />)
  expect(await screen.findByRole('link', { name: 'Choose language models' })).toHaveAttribute(
    'href',
    '/settings/llm?add=1&provider=openai_chatgpt_plan'
  )
  expect(screen.queryByLabelText('API key')).toBeNull()
})
