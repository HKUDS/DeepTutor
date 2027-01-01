import { describe, expect, it } from 'vitest'
import {
  discoveredModelIds,
  discoveredModelsEdit,
  missingDiscoveredModelIds,
} from '@/lib/discovered-model-sync'
import type { CatalogModel, CatalogProfile, Discovery } from '@/lib/model-catalog-types'
import type { ProviderSource } from '@/lib/provider-registry'

const CHECKED_AT = '2026-01-02T03:04:05Z'

function listing(): Discovery {
  return {
    status: 'connected',
    checked_at: CHECKED_AT,
    capabilities: [{ category: 'llm', evidence: 'metadata' }],
    models: [
      { id: 'group/chat', services: ['llm'], context_window: 131072 },
      { id: 'auto/ultimate', services: ['llm'] },
      { id: 'group/embed-helper', services: ['embedding'] },
      { id: 'group/voice', services: ['tts'] },
      { id: 'auto/unsorted' },
      { id: 'auto/fast', services: ['llm'], context_window: 65536 },
    ],
  }
}

function profileWith(models: CatalogModel[]): CatalogProfile {
  return {
    id: 'llm-profile-demo',
    name: 'Gateway',
    binding: 'custom',
    base_url: 'https://gateway.example/v1',
    api_key: '***',
    api_version: '',
    discovery: listing(),
    models,
  }
}

function providerFor(profile: CatalogProfile): ProviderSource {
  return {
    id: 'llm:llm-profile-demo',
    ref: { service: 'llm', profile_id: 'llm-profile-demo' },
    name: 'Gateway',
    provider: 'custom',
    service: 'llm',
    source: profile,
  }
}

describe('discovered model sync', () => {
  it('offers only connected, classified models for the service, once each', () => {
    expect(discoveredModelIds(listing(), 'llm')).toEqual([
      'group/chat',
      'auto/ultimate',
      'auto/fast',
    ])
    // Task models are language models too, and embeddings never bleed in.
    expect(discoveredModelIds(listing(), 'task')).toEqual([
      'group/chat',
      'auto/ultimate',
      'auto/fast',
    ])
    expect(discoveredModelIds(listing(), 'embedding')).toEqual(['group/embed-helper'])
    expect(discoveredModelIds({ status: 'auth_error', models: listing().models }, 'llm')).toEqual(
      []
    )
    expect(discoveredModelIds(undefined, 'llm')).toEqual([])
  })

  it('counts saved IDs as present and blank placeholders as still missing', () => {
    const profile = profileWith([
      { id: 'llm-model-saved', name: 'My chat model', model: 'group/chat' },
      { id: 'llm-model-blank', name: 'New model', model: '' },
    ])
    expect(missingDiscoveredModelIds(profile, profile.discovery, 'llm')).toEqual([
      'auto/ultimate',
      'auto/fast',
    ])
  })

  it('builds one registry edit with new metadata, filled blanks, and untouched saved rows', () => {
    const saved: CatalogModel = {
      id: 'llm-model-saved',
      name: 'My chat model',
      model: 'group/chat',
      context_window: '8192',
      capabilities: { vision: true, reasoning: true },
    }
    const blank: CatalogModel = { id: 'llm-model-blank', name: 'New model', model: '' }
    const existing = [saved, blank]
    const before = structuredClone(existing)
    const profile = profileWith(existing)
    const provider = providerFor(profile)

    const edit = discoveredModelsEdit({
      service: 'llm',
      profileId: profile.id,
      existingModels: existing,
      option: undefined,
      provider,
    })

    expect(existing).toEqual(before)
    expect(edit?.kind).toBe('model')
    expect(edit?.service).toBe('llm')
    expect(edit?.profile_id).toBe('llm-profile-demo')
    const models = edit?.models ?? []
    expect(models).toHaveLength(2)
    // The blank placeholder becomes the first missing model instead of staying invalid.
    expect(models[0]).toMatchObject({
      id: 'llm-model-blank',
      name: 'auto/ultimate',
      model: 'auto/ultimate',
      provider_ref: provider.ref,
    })
    expect(models[0]).not.toHaveProperty('context_window')
    // A new row carries the listing's window and the provider that produced it.
    expect(models[1]).toMatchObject({
      name: 'auto/fast',
      model: 'auto/fast',
      context_window: '65536',
      context_window_source: 'metadata',
      context_window_detected_at: CHECKED_AT,
      provider_ref: provider.ref,
    })
    expect(models[1].id).toMatch(/^llm-model-/)
    expect(models[1].id).not.toBe(saved.id)
    expect(edit?.default_id).toBeUndefined()
  })

  it('returns null when the listing has nothing new', () => {
    const profile = profileWith([
      { id: 'llm-model-chat', name: 'chat', model: 'group/chat' },
      { id: 'llm-model-ultimate', name: 'ultimate', model: 'auto/ultimate' },
      { id: 'llm-model-fast', name: 'fast', model: 'auto/fast' },
    ])
    expect(
      discoveredModelsEdit({
        service: 'llm',
        profileId: profile.id,
        existingModels: profile.models,
        option: undefined,
        provider: providerFor(profile),
      })
    ).toBeNull()
  })

  it('maps a task provider to the language models its listing classified', () => {
    const profile: CatalogProfile = {
      ...profileWith([]),
      id: 'task-profile-demo',
      models: [],
    }
    const provider: ProviderSource = {
      id: 'task:task-profile-demo',
      ref: { service: 'task', profile_id: 'task-profile-demo' },
      name: 'Gateway',
      provider: 'custom',
      service: 'task',
      source: profile,
    }
    const edit = discoveredModelsEdit({
      service: 'task',
      profileId: profile.id,
      existingModels: profile.models,
      option: { value: 'custom', label: 'Custom' },
      provider,
    })
    expect(edit?.service).toBe('task')
    expect(edit?.models?.map(model => model.model)).toEqual([
      'group/chat',
      'auto/ultimate',
      'auto/fast',
    ])
    expect(edit?.models?.[0]).toMatchObject({
      name: 'group/chat',
      provider_ref: provider.ref,
    })
    expect(edit?.models?.[0].id).toMatch(/^task-model-/)
  })
})
