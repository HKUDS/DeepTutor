import { describe, expect, it } from 'vitest'

import type { Discovery, ProviderOption } from '../lib/model-catalog-types'
import { modelChoices, providerCatalog } from '../lib/provider-catalog'
import { keyPageUrl } from '../lib/quick-setup-presets'

const connected = (models: Discovery['models']): Discovery => ({ status: 'connected', models })
const ids = (rows: ReturnType<typeof modelChoices>, unsorted: boolean) =>
  rows.filter(row => row.unsorted === unsorted).map(row => row.id)

describe('modelChoices', () => {
  it('leaves out models the vendor lists for something else', () => {
    const rows = modelChoices(
      'llm',
      connected([
        { id: 'chat-1', services: ['llm'] },
        { id: 'rerank-1', services: [] },
        { id: 'mystery-1' },
      ]),
      []
    )
    expect(ids(rows, false)).toEqual(['chat-1'])
    expect(ids(rows, true)).toEqual(['mystery-1'])
  })

  it('offers the known models when the listing names none for this service', () => {
    const rows = modelChoices('tts', connected([{ id: 'chat-1', services: ['llm'] }]), ['voice-1'])
    expect(rows).toEqual([{ id: 'voice-1', recommended: true, unsorted: false }])
  })
})

describe('search vendors', () => {
  const option = (value: string): ProviderOption => ({ value, label: value })
  const providers = {
    ...{ task: [], embedding: [], tts: [], stt: [], imagegen: [], videogen: [] },
    llm: [option('moonshot'), option('openai')],
    search: [option('none'), option('moonshot'), option('exa')],
  }

  it('appear next to model vendors, once each, and alone on the search page', () => {
    const everything = providerCatalog(providers, [], 'en')
    expect(everything.map(item => item.value).sort()).toEqual(['exa', 'moonshot', 'openai'])
    expect(everything.find(item => item.value === 'exa')?.services).toEqual(['search'])
    expect(everything.find(item => item.value === 'moonshot')?.services).toEqual(['llm', 'search'])
    const search = providerCatalog(providers, [], 'en', 'search')
    expect(search.map(item => item.value).sort()).toEqual(['exa', 'moonshot'])
  })

  it('say where their keys come from', () => {
    expect(keyPageUrl('exa')).toBe('https://dashboard.exa.ai/api-keys')
    // A vendor that also serves models has one key page for both.
    expect(keyPageUrl('deepseek')).toBe('https://platform.deepseek.com/api_keys')
    expect(keyPageUrl('searxng')).toBeUndefined()
  })
})
