import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { LocalAgentConnections } from '@/components/settings/LocalAgentConnections'
import { localModelUpdate, localProfile, type LocalAgent } from '@/lib/local-agents'
import type { CatalogService } from '@/lib/model-catalog-types'

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  saveProvider: vi.fn(),
  saveRegistry: vi.fn(),
  auth: { statusAvailable: true, enabled: false, authenticated: true },
}))

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => mocks.auth }))
vi.mock('@/shared/api/client', () => ({ apiFetch: mocks.api, apiUrl: (path: string) => path }))
vi.mock('@/features/settings/store/SettingsStore', () => ({
  useSettings: () => ({
    catalog: { services: { llm, task } },
    catalogEditable: true,
    draftState,
    saveProvider: mocks.saveProvider,
    saveRegistry: mocks.saveRegistry,
  }),
}))

const codex = {
  id: 'codex',
  name: 'Codex',
  status: 'ready',
  account: 'a***@e***',
  plan: 'plus',
  binding: 'codex_cli',
  capabilities: ['inference'],
  models: [
    { id: 'codex-cli/account/a', name: 'a' },
    {
      id: 'codex-cli/account/b',
      name: 'b',
      vision: true,
      supported_reasoning_efforts: ['low', 'high'],
    },
  ],
} satisfies LocalAgent

const reply = (agents: unknown[], enabled = true) => Response.json({ enabled, agents })
let llm: CatalogService
let task: CatalogService
let draftState: string

beforeEach(() => {
  mocks.api.mockReset().mockImplementation(async () => reply([codex]))
  mocks.auth.enabled = false
  llm = { profiles: [], active_profile_id: null }
  task = { profiles: [], active_profile_id: null }
  draftState = 'clean'
})

it('discovers without inference or activation, then saves just the chosen account-bound model', async () => {
  render(<LocalAgentConnections />)
  expect(await screen.findByText(/ChatGPT Plus/)).toHaveTextContent('a***@e***')
  expect(mocks.api).toHaveBeenCalledExactlyOnceWith(
    '/api/settings/local-agents/discover',
    expect.objectContaining({
      method: 'POST',
      headers: { 'X-DeepTutor-Local-Agents': '1' },
    })
  )
  expect(mocks.saveProvider).not.toHaveBeenCalled()
  expect(mocks.saveRegistry).not.toHaveBeenCalled()
  fireEvent.change(screen.getByRole('combobox'), { target: { value: codex.models[1].id } })
  fireEvent.click(screen.getByText('Use existing login'))
  expect(mocks.saveProvider).toHaveBeenCalledExactlyOnceWith('llm', {
    id: expect.any(String),
    binding: 'codex_cli',
    name: 'Codex CLI',
    api_key: '',
    base_url: '',
    api_version: '',
    models: [
      {
        id: expect.any(String),
        name: 'b',
        model: codex.models[1].id,
        codex_cli_vision: true,
        capabilities: { vision: true },
        codex_supported_reasoning_levels: ['low', 'high'],
      },
    ],
  })
})

it('offers an explicit capability update for the same model without activating or replacing it', async () => {
  const current = { ...codex.models[0], vision: true, supported_reasoning_efforts: ['high'] }
  const profile = localProfile(codex, current)
  const model = profile.models[0]
  model.name = 'My tutor'
  model.context_window = '64000'
  model.reasoning_effort = 'high'
  model.capabilities!.tools = false
  llm = { profiles: [profile], active_profile_id: 'other', active_model_id: 'other' }
  const changed = { ...current, vision: false, supported_reasoning_efforts: ['low', 'high'] }
  mocks.api.mockResolvedValueOnce(reply([{ ...codex, models: [current] }]))
    .mockResolvedValueOnce(reply([{ ...codex, models: [changed] }]))
  render(<LocalAgentConnections />)
  await screen.findByText('Set as default')
  expect(screen.queryByText('Update model capabilities')).toBeNull()
  fireEvent.click(screen.getByText('Refresh'))
  const update = await screen.findByText('Update model capabilities')
  expect(mocks.saveRegistry).not.toHaveBeenCalled()
  fireEvent.click(update)
  expect(mocks.saveRegistry).toHaveBeenCalledExactlyOnceWith({
    kind: 'model', service: 'llm', profile_id: profile.id, model_id: model.id,
    model: {
      id: model.id,
      model: model.model,
      codex_cli_vision: false,
      capabilities: { tools: false, vision: false },
      codex_supported_reasoning_levels: ['low', 'high'],
    },
  })
  expect(mocks.saveProvider).not.toHaveBeenCalled()
  expect(model.capabilities).toEqual({ tools: false, vision: true })
})

it('keeps vision overrides and resets only a retired reasoning effort when syncing', () => {
  const model = localProfile(codex, codex.models[1]).models[0]
  model.capabilities!.vision = false
  model.reasoning_effort = 'high'
  const live = { ...codex.models[1], supported_reasoning_efforts: ['low'] }
  expect(localModelUpdate(model, { ...live, id: 'codex-cli/another/b' })).toBeNull()
  expect(localModelUpdate(model, { ...live, supported_reasoning_efforts: ['high', 'low'] })).toBeNull()
  const updated = { ...model, ...localModelUpdate(model, live) }
  expect(updated.reasoning_effort).toBe('')
  expect(updated.capabilities?.vision).toBe(false)
  expect(localModelUpdate(updated, { ...live, vision: false })).toBeNull()
  expect(localModelUpdate(updated, live)).toBeNull()
})

it('does not offer disconnect for a configured fallback', async () => {
  const profile = localProfile(codex, codex.models[0])
  llm = {
    profiles: [profile], active_profile_id: 'other', active_model_id: 'other',
    fallbacks: [{ profile_id: profile.id, model_id: profile.models[0].id }],
  }
  render(<LocalAgentConnections />)
  expect(await screen.findByText('Remove this model from the fallback chain first.')).toBeVisible()
  expect(screen.queryByText('Disconnect')).not.toBeInTheDocument()
})

it('refreshes login status, routes custom configurations to manual setup, and never renders diagnostic fields', async () => {
  mocks.api.mockResolvedValueOnce(reply([])).mockResolvedValueOnce(
    reply([
      {
        ...codex,
        status: 'login_required',
        login_command: 'codex login',
        diagnostic: 'private error',
      },
      { id: 'claude_code', name: 'Claude Code', status: 'custom' },
    ])
  )
  render(<LocalAgentConnections />)
  await screen.findByText(/No local services found/)
  fireEvent.click(screen.getByText('Refresh'))
  await screen.findByText('codex login')
  expect(screen.queryByText('private error')).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  expect(screen.getByText(/Custom configuration/)).toBeInTheDocument()
  expect(screen.getAllByRole('link').map(link => link.getAttribute('href'))).toContain(
    '/settings/agent-claude-code'
  )
})

it('switches without duplicating a saved model and disconnects through the registry alone', async () => {
  const profile = localProfile(codex, codex.models[0])
  llm = { profiles: [profile], active_profile_id: 'other', active_model_id: 'other' }
  render(<LocalAgentConnections />)
  fireEvent.click(await screen.findByText('Set as default'))
  const selection = { service: 'llm', profile_id: profile.id, model_id: profile.models[0].id }
  expect(mocks.saveRegistry).toHaveBeenCalledWith({ kind: 'default', ...selection })
  expect(mocks.saveProvider).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Disconnect'))
  expect(mocks.saveRegistry).toHaveBeenCalledTimes(1)
  await act(async () => {
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByText('Disconnect', { selector: 'button' })
    )
  })
  expect(mocks.saveRegistry).toHaveBeenLastCalledWith({ kind: 'model', ...selection, delete: true })
  expect(mocks.api).toHaveBeenCalledTimes(1)
})

it('never reuses an old account just because its model has the same name', async () => {
  const profile = localProfile(codex, { id: 'codex-cli/previous/a', name: 'a' })
  llm = {
    profiles: [profile],
    active_profile_id: profile.id,
    active_model_id: profile.models[0].id,
  }
  task.overrides = {
    title: {
      mode: 'reference',
      selection: { profile_id: profile.id, model_id: profile.models[0].id },
    },
  }
  render(<LocalAgentConnections />)
  expect(await screen.findByText(/Choose another background/)).toBeInTheDocument()
  expect(screen.queryByText('Disconnect')).not.toBeInTheDocument()
  fireEvent.click(screen.getByText('Set as default'))
  expect(mocks.saveRegistry).not.toHaveBeenCalled()
  expect(mocks.saveProvider.mock.calls[0][1].models[0].model).toBe(codex.models[0].id)
})

it('requires a fresh workspace check before allowing a connection', async () => {
  mocks.api.mockResolvedValueOnce(reply([{ ...codex, status: 'workspace_unavailable' }]))
  render(<LocalAgentConnections />)
  await screen.findByText('Could not refresh — retry')
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  fireEvent.click(screen.getByText('Refresh'))
  expect(await screen.findByText('Use existing login')).toBeEnabled()
  expect(mocks.saveProvider).not.toHaveBeenCalled()
})

it('does not save over a draft', async () => {
  draftState = 'unsaved'
  render(<LocalAgentConnections />)
  expect(await screen.findByText('Use existing login')).toBeDisabled()
})

it('skips multi-user sessions and hides disabled backends', async () => {
  mocks.auth.enabled = true
  const view = render(<LocalAgentConnections />)
  expect(mocks.api).not.toHaveBeenCalled()
  mocks.auth.enabled = false
  mocks.api.mockResolvedValueOnce(reply([codex], false))
  view.rerender(<LocalAgentConnections />)
  await waitFor(() => expect(screen.queryByRole('region')).not.toBeInTheDocument())
  expect(mocks.api).toHaveBeenCalledTimes(1)
})

it('cancels the pending discovery when the user leaves', () => {
  mocks.api.mockReturnValueOnce(new Promise(() => {}))
  const view = render(<LocalAgentConnections />)
  const { signal } = mocks.api.mock.calls[0][1]
  view.unmount()
  expect(signal.aborted).toBe(true)
})

it('distinguishes saved workspaces without retaining the account email', () => {
  const model = { id: 'codex-cli/abc123456789abcdef123456/example', name: 'example' }
  const saved = localProfile(codex, model)
  expect(saved.name).toBe('Codex CLI · abc123')
  expect(JSON.stringify(saved)).not.toContain(codex.account)
})
