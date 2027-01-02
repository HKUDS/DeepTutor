import { readFileSync, existsSync } from 'node:fs'
import path from 'node:path'
import { describe, it, expect } from 'vitest'
import {
  PROVIDER_ICONS,
  providerIconSpec,
  providerBadge,
  formatProviderLabel,
  formatConfiguredProviderName,
} from '../lib/provider-branding'

const root = path.resolve(process.cwd(), '..')
const asset = (file: string) => path.join(root, 'web/public/provider-icons', file)

describe('provider branding', () => {
  it('covers every branded provider in all service registries', () => {
    const llm = readFileSync(path.join(root, 'deeptutor/services/provider_registry.py'), 'utf8')
    const services = ['provider_runtime', 'search_providers', 'generation_providers']
      .map(file => readFileSync(path.join(root, `deeptutor/services/config/${file}.py`), 'utf8'))
      .join('\n')
    const ids = new Set([
      ...Array.from(llm.matchAll(/name="([a-z_]+)"/g), m => m[1]),
      ...Array.from(services.matchAll(/^    "([a-z_]+)": \w+ProviderSpec\(/gm), m => m[1]),
    ])
    // Y-API and google-browser-scraper have no verified official brand asset;
    // retain the generic fallback. `local` is the web_fetch extraction backend
    // (FETCH_PROVIDERS), not a brandable search/LLM provider.
    const generic = new Set([
      'none', 'custom', 'custom_anthropic', 'custom_openai_sdk', 'custom_chat', 'y_api',
      'google_browser_scraper', 'xai', // No bundled verified xAI brand asset yet.
      'litellm', // No bundled verified LiteLLM brand asset yet.
      'deepgram', // No bundled verified Deepgram brand asset yet.
      'local',
      // No verified brand asset is bundled for these yet.
      'kagi', 'linkup', 'parallel', 'qiniu_search', 'serpapi', 'tencent_search', 'tencent_tokenhub',
      'valyu', 'vidu',
    ])
    expect(ids.size).toBeGreaterThan(50)
    for (const id of ids) {
      if (generic.has(id)) expect(providerIconSpec(id), id).toBeUndefined()
      else expect(providerIconSpec(id), id).toBeDefined()
    }
  })

  it('ships every referenced asset, including dark variants, without external SVG content', () => {
    for (const spec of Object.values(PROVIDER_ICONS)) {
      for (const file of [spec.file, spec.darkFile].filter(Boolean) as string[]) {
        expect(existsSync(asset(file)), file).toBe(true)
        const content = readFileSync(asset(file))
        expect(content.length, file).toBeGreaterThan(100)
        if (file.endsWith('.svg')) {
          const svg = content.toString()
          expect(svg).toContain('<svg')
          expect(svg).not.toMatch(/<script|<foreignObject|\bon\w+=|(?:href|src)=["']https?:/i)
        }
      }
    }
  })

  it('resolves legacy aliases but leaves unknown custom brands generic', () => {
    expect(providerIconSpec(' workbuddy ')).toEqual(providerIconSpec('codebuddy'))
    expect(providerIconSpec('atlas_cloud')).toEqual(providerIconSpec('atlascloud'))
    for (const id of ['my-gateway', '__proto__', 'constructor', '', null]) {
      expect(providerIconSpec(id)).toBeUndefined()
    }
  })

  it('marks partner and sponsor providers without labelling unrelated providers', () => {
    expect(providerBadge('siliconflow')).toBe('Partner')
    expect(providerBadge('modelgo')).toBe('Sponsor')
    expect(providerBadge('modelflare')).toBe('Sponsor')
    expect(providerBadge('openai')).toBeUndefined()
    expect(providerBadge('__proto__')).toBeUndefined()
  })

  it('adds Chinese originals once and preserves user account names', () => {
    expect(formatProviderLabel('deepseek', 'DeepSeek', 'zh')).toBe('DeepSeek（深度求索）')
    expect(formatProviderLabel('dashscope', 'Aliyun DashScope', 'zh')).toBe('Aliyun DashScope（阿里云百炼）')
    expect(formatProviderLabel('deepseek', 'DeepSeek（深度求索）', 'zh')).toBe('DeepSeek（深度求索）')
    expect(formatConfiguredProviderName('moonshot', 'Moonshot', 'zh')).toBe('Moonshot（月之暗面）')
    expect(formatConfiguredProviderName('deepseek', 'My study account', 'zh')).toBe('My study account')
    expect(formatProviderLabel('openai', 'OpenAI', 'zh')).toBe('OpenAI')
  })

  it('omits Chinese branding in every non-Chinese UI locale without altering custom names', () => {
    for (const language of ['en', 'fr', 'de', 'uk', 'pl', 'vi', 'pt', 'ja', 'tr']) {
      expect(formatProviderLabel('deepseek', 'DeepSeek', language)).toBe('DeepSeek')
      expect(formatProviderLabel('deepseek', 'DeepSeek（深度求索）', language)).toBe('DeepSeek')
      expect(formatConfiguredProviderName('moonshot', 'Moonshot（月之暗面）', language)).toBe('Moonshot')
      expect(formatConfiguredProviderName('deepseek', '我的学习账号（深度求索）', language)).toBe('我的学习账号（深度求索）')
    }
    expect(formatProviderLabel('deepseek', 'DeepSeek', 'zh-CN')).toBe('DeepSeek（深度求索）')
  })
})
