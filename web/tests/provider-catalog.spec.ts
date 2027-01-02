import { describe, expect, it } from 'vitest'

import type { Discovery, ProviderOption } from '../lib/model-catalog-types'
import {
  connectionFields,
  modelChoices,
  newConnectionValues,
  providerCatalog,
  suggestedModels,
  type ProviderCatalogOption,
} from '../lib/provider-catalog'
import { copyConnection } from '../lib/own-connection'
import type { ProviderSource } from '../lib/provider-registry'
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

  it('pins live backend recommended_models in ranked order ahead of remaining chat models', () => {
    const discovery: Discovery = {
      status: 'connected',
      models: [
        { id: 'Qwen/Qwen3.5-9B', services: ['llm'] },
        { id: 'Qwen/Qwen3.8-27B', services: ['llm'] },
        { id: 'deepseek-ai/DeepSeek-V4.1-Flash', services: ['llm'] },
        { id: 'zai-org/GLM-5.3-Flash', services: ['llm'] },
      ],
      recommended_models: [
        'deepseek-ai/DeepSeek-V4.1-Flash',
        'zai-org/GLM-5.3-Flash',
        'Qwen/Qwen3.8-27B',
      ],
    }
    const rows = modelChoices('llm', discovery, ['Qwen/Qwen3.5-9B'])
    expect(rows.filter(r => r.recommended).map(r => r.id)).toEqual([
      'deepseek-ai/DeepSeek-V4.1-Flash',
      'zai-org/GLM-5.3-Flash',
      'Qwen/Qwen3.8-27B',
    ])
    expect(rows.find(r => r.id === 'Qwen/Qwen3.5-9B')?.recommended).toBe(false)
  })

  it('prefers backend option.recommended_models in suggestedModels over static presets', () => {
    const option: ProviderOption = {
      value: 'siliconflow',
      label: 'SiliconFlow',
      recommended_models: ['deepseek-ai/DeepSeek-V4.1-Flash', 'Qwen/Qwen3.8-27B'],
    }
    expect(suggestedModels('llm', 'siliconflow', option)).toEqual([
      'deepseek-ai/DeepSeek-V4.1-Flash',
      'Qwen/Qwen3.8-27B',
    ])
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

describe('SiliconFlow regions', () => {
  const llm: ProviderCatalogOption = {
    value: 'siliconflow',
    label: 'SiliconFlow',
    base_url: 'https://api.siliconflow.cn/v1',
    service: 'llm',
    services: ['llm', 'embedding'],
  }
  const embedding: ProviderCatalogOption = {
    ...llm,
    base_url: 'https://api.siliconflow.cn/v1/embeddings',
    service: 'embedding',
  }

  it('starts a new connection on the region the interface language implies', () => {
    expect(newConnectionValues(llm, 'SiliconFlow', 'zh-CN').base_url).toBe(
      'https://api.siliconflow.cn/v1'
    )
    expect(newConnectionValues(llm, 'SiliconFlow', 'pt-BR').base_url).toBe(
      'https://api.siliconflow.com/v1'
    )
    expect(newConnectionValues(embedding, 'SiliconFlow', 'pt-BR').base_url).toBe(
      'https://api.siliconflow.com/v1/embeddings'
    )
  })

  it('keeps the Global address and collapses China to the vendor default', () => {
    const global = newConnectionValues(llm, 'SiliconFlow', 'en')
    expect(connectionFields(llm, global).base_url).toBe('https://api.siliconflow.com/v1')
    const china = newConnectionValues(llm, 'SiliconFlow', 'zh')
    expect(connectionFields(llm, china).base_url).toBe('')
  })

  it('points linked embedding setup at the connection region', () => {
    const source = (base_url: string): ProviderSource =>
      ({
        id: 'connection:saved',
        ref: { connection_id: 'saved' },
        name: 'SiliconFlow',
        provider: 'siliconflow',
        source: {
          id: 'saved',
          name: 'SiliconFlow',
          provider: 'siliconflow',
          source_service: 'llm',
          api_key: '***',
          base_url,
          api_version: '',
        },
      }) as ProviderSource
    const providers = {
      llm: [{ value: 'siliconflow', label: 'SiliconFlow', base_url: llm.base_url }],
      embedding: [{ value: 'siliconflow', label: 'SiliconFlow', base_url: embedding.base_url }],
    } as never
    const ref = {
      connection_id: 'saved',
      binding: 'siliconflow',
      default_base_url: 'https://api.siliconflow.cn/v1/embeddings',
    }
    // Even though the stored default names the China endpoint, a Global
    // connection derives its embedding address from its own host.
    expect(
      copyConnection(source('https://api.siliconflow.com/v1'), 'embedding', ref, providers)
        .base_url
    ).toBe('https://api.siliconflow.com/v1/embeddings')
    // Existing China connections keep resolving through the vendor default.
    expect(copyConnection(source(''), 'embedding', ref, providers).base_url).toBe('')
    expect(
      copyConnection(source('https://api.siliconflow.cn/v1'), 'embedding', ref, providers)
        .base_url
    ).toBe('')
  })
})
