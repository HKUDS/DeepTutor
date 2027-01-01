import type {
  ApiFormat,
  Catalog,
  CatalogConnection,
  CatalogModel,
  ConnectionTarget,
  Discovery,
  ProviderOption,
  ProviderServiceOverrides,
  ServiceName,
} from './model-catalog-types'
import { discoveredWindow } from './context-window-settings'
import {
  modelProviderRef,
  providerAdapter,
  providerIdentity,
  PROVIDER_SERVICES,
  REGISTRY_SERVICES,
  type ProviderSource,
  type RegistryEdit,
} from './provider-registry'
import {
  featuredProviderIds,
  findQuickPreset,
  regionOfUrl,
  regionUrl,
  resolveQuickPresetRegion,
} from './quick-setup-presets'
import { randomUuid } from './random-uuid'
import { voiceModelOptions } from './voice-settings'

type Providers = Record<ServiceName, ProviderOption[]>

/** One vendor as the provider picker lists it. */
export type ProviderCatalogOption = ProviderOption & {
  /** The service whose table describes the vendor's connection. */
  service: ServiceName
  /** Everything one key for this vendor can serve. */
  services: ServiceName[]
}

/** Task models are language models; every other service is its own kind. */
export const serviceKind = (service: ServiceName): ServiceName =>
  service === 'task' ? 'llm' : service

const PARTNER_ORDER = ['deeptutor', 'modelgo', 'modelflare', 'siliconflow']

/**
 * The vendors to offer, from the same tables the runtime resolves against.
 *
 * With a `service`, only vendors that serve it, under the name that service
 * knows them by. Without one, every vendor once: a name that only exists as one
 * service's alias of another vendor (Aliyun embeddings are DashScope) is left
 * to that vendor. Legacy aliases still resolve saved accounts but are never
 * offered for a new one.
 */
export function providerCatalog(
  providers: Providers,
  targets: ConnectionTarget[],
  language: string,
  service?: ServiceName
): ProviderCatalogOption[] {
  const kinds = service ? [serviceKind(service)] : REGISTRY_SERVICES
  const aliases = new Set(
    targets.flatMap(target =>
      Object.values(target.services)
        .map(entry => entry.provider)
        .filter(name => name !== target.provider)
    )
  )
  const found = new Map<string, ProviderCatalogOption>()
  for (const kind of kinds)
    for (const option of providers[kind] ?? []) {
      const { value, status } = option
      if (value === 'none' || (status && status !== 'supported')) continue
      if (found.has(value) || (!service && aliases.has(value))) continue
      const target = targets.find(item => item.provider === value)
      found.set(value, {
        ...option,
        service: kind,
        services: PROVIDER_SERVICES.filter(
          item =>
            Boolean(target?.services[item]) ||
            providers[item]?.some(p => p.value === value && (!p.status || p.status === 'supported'))
        ),
      })
    }
  const order = [...PARTNER_ORDER, ...featuredProviderIds(language)]
  const rank = (value: string) => {
    const index = order.indexOf(value)
    return index === -1 ? order.length : index
  }
  return [...found.values()].sort(
    (a, b) => rank(a.value) - rank(b.value) || a.label.localeCompare(b.label)
  )
}

/** What a service's own table says about a vendor, which owns its defaults. */
export function serviceOption(
  providers: Providers,
  targets: ConnectionTarget[],
  service: ServiceName,
  provider: string
): ProviderOption | undefined {
  const kind = serviceKind(service)
  const name =
    targets.find(target => target.provider === provider)?.services[kind]?.provider ?? provider
  return providers[kind]?.find(option => option.value === name)
}

export function defaultBaseUrl(
  option: ProviderOption | undefined,
  apiFormat: string | undefined
): string {
  return option?.base_urls?.[apiFormat || 'auto'] || option?.base_url || ''
}

/** The table entry that describes a saved account's own connection. */
export function sourceOption(source: ProviderSource, providers: Providers): ProviderCatalogOption {
  const service =
    source.service ??
    ('source_service' in source.source ? source.source.source_service : undefined) ??
    'llm'
  const known = providers[service]?.find(option => option.value === source.provider)
  // A vendor no longer in the tables keeps its saved name and stays editable.
  return { value: source.provider, label: source.provider, ...known, service, services: [] }
}

/** Where an account without an address of its own is reached. */
export function sourceBaseUrl(source: ProviderSource, providers: Providers): string {
  const option = sourceOption(source, providers)
  return defaultBaseUrl(option, source.source.api_format || option.default_api_format)
}

/** The connection half of an entry, shared by saved accounts and one-off keys. */
export type ConnectionValues = Pick<
  CatalogConnection,
  | 'name'
  | 'api_key'
  | 'base_url'
  | 'api_version'
  | 'api_format'
  | 'extra_headers'
  | 'app_id'
  | 'proxy'
  | 'service_overrides'
>

export function newConnectionValues(
  option: ProviderCatalogOption,
  label: string,
  language: string
): ConnectionValues {
  const preset = findQuickPreset(option.value)
  const api_format = (option.default_api_format as ApiFormat) || 'auto'
  const address = defaultBaseUrl(option, api_format)
  const region =
    preset && regionOfUrl(preset, address) && resolveQuickPresetRegion(preset, null, language)
  return {
    name: label,
    api_key: '',
    // Regions are separate platforms, so the address says which one the key is for.
    base_url: region ? regionUrl(region, address) : '',
    api_version: '',
    api_format,
  }
}

/** A saved connection as the form edits it. */
export function sourceValues(source: ProviderSource, option: ProviderOption): ConnectionValues {
  const saved = source.source
  return {
    name: saved.name,
    api_key: saved.api_key,
    base_url: saved.base_url,
    api_version: saved.api_version,
    api_format: saved.api_format || (option.default_api_format as ApiFormat) || 'auto',
    ...(saved.extra_headers ? { extra_headers: saved.extra_headers } : {}),
    ...(saved.app_id ? { app_id: saved.app_id } : {}),
    ...(saved.proxy ? { proxy: saved.proxy } : {}),
    ...(saved.service_overrides ? { service_overrides: saved.service_overrides } : {}),
  }
}

/** A blank URL follows the vendor's own default for each service. */
export function connectionFields(
  option: ProviderCatalogOption,
  values: ConnectionValues
): Record<string, unknown> {
  const url = values.base_url.trim()
  return {
    ...values,
    name: values.name.trim(),
    api_key: Array.isArray(values.api_key) ? values.api_key : values.api_key.trim(),
    base_url:
      url.replace(/\/+$/, '') === defaultBaseUrl(option, values.api_format).replace(/\/+$/, '')
        ? ''
        : url,
  }
}

export type ConnectionProblem = 'name' | 'key' | 'url' | null

export function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value.trim())
    return ['https:', 'http:'].includes(url.protocol) && Boolean(url.hostname) && !url.username
  } catch {
    return false
  }
}

/** The first thing missing before a connection can be tried. */
export function connectionProblem(
  option: ProviderOption,
  values: ConnectionValues
): ConnectionProblem {
  if (!values.name.trim()) return 'name'
  const url = values.base_url.trim()
  const needsUrl =
    option.requires_base_url ||
    (!defaultBaseUrl(option, values.api_format) &&
      option.requires_api_key !== false &&
      option.auth_mode !== 'oauth' &&
      option.requires_base_url === undefined)
  if (url ? !isHttpUrl(url) : needsUrl) return 'url'
  const key = Array.isArray(values.api_key) ? values.api_key.some(Boolean) : values.api_key.trim()
  // A relay the user runs themselves may take any key, or none.
  if (!key && option.requires_api_key !== false && !option.value.startsWith('custom')) return 'key'
  return null
}

export type ModelChoiceRow = {
  id: string
  recommended: boolean
  /** Neither the vendor nor the name says what this model does. */
  unsorted: boolean
}

/** Known-good IDs for a service, best first. */
export function suggestedModels(
  service: ServiceName,
  provider: string,
  option: ProviderOption | undefined
): string[] {
  const known =
    serviceKind(service) === 'llm'
      ? option?.recommended_models?.length
        ? option.recommended_models
        : (findQuickPreset(provider)?.recommendedModels ?? [])
      : (option?.models ?? [])
  return [...new Set([...known, option?.default_model ?? ''].filter(Boolean))]
}

/**
 * The models to offer for one service.
 *
 * A vendor's own listing is what the account can call, so once it names models
 * for this service the suggestions only mark entries in it. Speech, image and
 * other models are often left out of a listing, so those services fall back to
 * the known IDs; chat models never are. Models of an unknown kind stay
 * reachable, marked as such.
 */
export function modelChoices(
  service: ServiceName,
  discovery: Discovery | undefined,
  suggested: string[]
): ModelChoiceRow[] {
  const kind = serviceKind(service)
  const listed = discovery?.status === 'connected' ? discovery.models : []
  const matched = [
    ...new Set(
      listed
        .filter(m => m.services?.includes(kind))
        .map(m => m.id.trim())
        .filter(Boolean)
    ),
  ]
  const unsorted = [
    ...new Set(
      listed
        .filter(m => !m.services)
        .map(m => m.id.trim())
        .filter(Boolean)
    ),
  ]
  const complete = matched.length > 0 || (kind === 'llm' && listed.length > 0)
  const pool = [...matched, ...unsorted]
  const liveRecommended =
    kind === 'llm' && discovery?.status === 'connected' && discovery.recommended_models?.length
      ? [
          ...new Set(
            discovery.recommended_models
              .map(id => id.trim())
              .filter(id => Boolean(id) && pool.includes(id))
          ),
        ]
      : []
  const recommended: string[] = [...liveRecommended]
  if (recommended.length === 0) {
    for (const name of suggested) {
      const exact = pool.find(id => id.toLowerCase() === name.toLowerCase())
      // Dated and namespaced releases of the same model carry its name.
      const match = exact ?? pool.find(id => id.toLowerCase().includes(name.toLowerCase()))
      if (match ? !recommended.includes(match) : !complete) recommended.push(match ?? name)
    }
  }
  const row = (id: string, isUnsorted: boolean): ModelChoiceRow => ({
    id,
    recommended: recommended.includes(id),
    unsorted: isUnsorted && !recommended.includes(id),
  })
  return [
    ...recommended.map(id => row(id, false)),
    ...matched.filter(id => !recommended.includes(id)).map(id => row(id, false)),
    ...unsorted.filter(id => !recommended.includes(id)).map(id => row(id, true)),
  ]
}

/** A catalog entry for one chosen model, with the defaults its service needs. */
export function newCatalogModel(
  service: ServiceName,
  modelId: string,
  option: ProviderOption | undefined,
  provider: { discovery?: Discovery; service_overrides?: ProviderServiceOverrides }
): CatalogModel {
  const isDefault = option?.default_model === modelId
  return {
    id: `${service}-model-${randomUuid()}`,
    name: modelId,
    model: modelId,
    ...(serviceKind(service) === 'llm' ? discoveredWindow(modelId, provider) : {}),
    ...(service === 'embedding' && isDefault && option?.default_dim
      ? { dimension: option.default_dim }
      : {}),
    ...(service === 'tts'
      ? {
          voice: (isDefault && option?.default_voice) || '',
          response_format: voiceModelOptions(option?.voice_options, modelId)?.formats[0] || 'mp3',
        }
      : {}),
  }
}

/**
 * Add models that use a saved account, or point search at it.
 *
 * Models of one service and account share a profile, so the account's name and
 * key stay in one place. `defaultId` is a model ID to switch to.
 */
export function savedModelsEdit(
  catalog: Catalog,
  service: ServiceName,
  source: ProviderSource,
  modelIds: string[],
  defaultId: string | null,
  providers: Providers,
  targets: ConnectionTarget[]
): RegistryEdit {
  const ref = providerAdapter(source, service, targets, providers)
  const own = catalog.services[service].profiles.find(
    profile =>
      !profile.managed_by &&
      !profile.provider_only &&
      providerIdentity(modelProviderRef(service, profile)) === source.id
  )
  const profile_id = own?.id ?? `${service}-profile-${randomUuid()}`
  if (service === 'search')
    return {
      kind: 'model',
      service,
      profile_id,
      config: { provider_ref: ref, ...(own ? {} : { display_name: source.name }) },
      default_id: profile_id,
    }
  const option = serviceOption(providers, targets, service, source.provider)
  const models = modelIds.map(id => ({
    ...newCatalogModel(service, id, option, source.source),
    provider_ref: ref,
  }))
  return {
    kind: 'model',
    service,
    profile_id,
    models,
    default_id: models.find(model => model.model === defaultId)?.id,
  }
}
