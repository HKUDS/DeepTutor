import React from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { CatalogProfile, Discovery } from '@/lib/model-catalog-types'
import type { ProviderSource } from '@/lib/provider-registry'
import { DiscoveredModelsSync } from '@/components/settings/DiscoveredModelsSync'

const mocks = vi.hoisted(() => ({
  settings: {} as any,
  saveRegistry: vi.fn(),
}))

vi.mock('@/features/settings/store/SettingsStore', () => ({
  useSettings: () => mocks.settings,
}))
vi.mock('@/lib/api', () => ({
  apiFetch: vi.fn(),
  apiUrl: (url: string) => url,
}))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, args?: any) =>
      key === 'settings.modelConnection.syncDiscovered'
        ? `Sync discovered models (${args?.count})`
        : key,
  }),
}))

const discovery: Discovery = {
  status: 'connected',
  checked_at: '2026-01-02T03:04:05Z',
  models: [
    { id: 'group/chat', services: ['llm'], context_window: 131072 },
    { id: 'auto/fast', services: ['llm'] },
    { id: 'group/embed-helper', services: ['embedding'] },
  ],
}

function setup(overrides: { saved?: boolean; discovery?: Discovery } = {}) {
  const profile: CatalogProfile = {
    id: 'llm-profile-demo',
    name: 'Gateway',
    binding: 'custom',
    base_url: 'https://gateway.example/v1',
    api_key: '***',
    api_version: '',
    discovery: overrides.discovery ?? discovery,
    models: [
      { id: 'llm-model-chat', name: 'My chat model', model: 'group/chat' },
      { id: 'llm-model-blank', name: 'New model', model: '' },
    ],
  }
  const provider: ProviderSource = {
    id: 'llm:llm-profile-demo',
    ref: { service: 'llm', profile_id: 'llm-profile-demo' },
    name: 'Gateway',
    provider: 'custom',
    service: 'llm',
    source: profile,
  }
  mocks.settings = {
    catalog: {
      services: {
        llm: { profiles: overrides.saved === false ? [] : [profile] },
      },
    },
    providers: { llm: [] },
    connectionTargets: [],
    applying: false,
    saveRegistry: mocks.saveRegistry,
  }
  return { profile, provider }
}

describe('DiscoveredModelsSync', () => {
  beforeEach(() => {
    mocks.saveRegistry.mockReset()
    mocks.saveRegistry.mockResolvedValue(true)
  })

  it('adds every missing model the listing classified for this service', () => {
    const { profile, provider } = setup()
    render(<DiscoveredModelsSync service="llm" profile={profile} provider={provider} />)
    const button = screen.getByRole('button', { name: 'Sync discovered models (1)' })
    fireEvent.click(button)
    expect(mocks.saveRegistry).toHaveBeenCalledTimes(1)
    const edit = mocks.saveRegistry.mock.calls[0][0]
    expect(edit).toMatchObject({
      kind: 'model',
      service: 'llm',
      profile_id: 'llm-profile-demo',
    })
    expect(edit.default_id).toBeUndefined()
    expect(edit.models).toHaveLength(1)
    expect(edit.models[0]).toMatchObject({
      id: 'llm-model-blank',
      name: 'auto/fast',
      model: 'auto/fast',
      provider_ref: provider.ref,
    })
  })

  it('stays hidden until the provider is saved with a connected listing', () => {
    const unsaved = setup({ saved: false })
    const view = render(
      <DiscoveredModelsSync service="llm" profile={unsaved.profile} provider={unsaved.provider} />
    )
    expect(view.container).toBeEmptyDOMElement()

    const failed = setup({ discovery: { status: 'auth_error', models: [] } })
    view.rerender(
      <DiscoveredModelsSync service="llm" profile={failed.profile} provider={failed.provider} />
    )
    expect(view.container).toBeEmptyDOMElement()
  })

  it('disappears once the listing has nothing left to add', () => {
    const { profile, provider } = setup()
    profile.models = [
      { id: 'llm-model-chat', name: 'My chat model', model: 'group/chat' },
      { id: 'llm-model-fast', name: 'fast', model: 'auto/fast' },
    ]
    const view = render(
      <DiscoveredModelsSync service="llm" profile={profile} provider={provider} />
    )
    expect(view.container).toBeEmptyDOMElement()
  })
})
