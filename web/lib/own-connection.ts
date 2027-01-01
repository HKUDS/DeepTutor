import { CHATGPT_PLAN_PROVIDER } from './chatgpt-plan'
import type {
  Catalog,
  CatalogModel,
  CatalogProfile,
  Discovery,
  ProviderOption,
  ProviderRef,
  ServiceName,
} from './model-catalog-types'
import {
  connectionFields,
  defaultBaseUrl,
  serviceKind,
  sourceBaseUrl,
  type ConnectionValues,
  type ProviderCatalogOption,
} from './provider-catalog'
import {
  modelProvider,
  modelProviderRef,
  providerIdentity,
  providerModels,
  providerRegistry,
  type ProviderSource,
  type RegistryModelRow,
} from './provider-registry'
import { randomUuid } from './random-uuid'

/** Everything that makes a profile a connection, as opposed to a list of models. */
const CONNECTION_FIELDS = [
  'name',
  'binding',
  'provider',
  'api_key',
  'base_url',
  'api_version',
  'api_format',
  'wire_api',
  'extra_headers',
  'app_id',
  'proxy',
  'discovery',
  'service_overrides',
  'credentials_from',
] as const satisfies readonly (keyof CatalogProfile)[]

export type OwnConnection = Omit<CatalogProfile, 'id' | 'models'>

const trimUrl = (url: string) => url.trim().replace(/\/+$/, '')
const REQUEST_PATHS =
  /\/(chat\/completions|responses|messages|embeddings|audio\/(speech|transcriptions)|(images|videos)\/generations)$/

/** Where `service` ends up when it uses an account made for another service. */
function serviceAddress(
  source: ProviderSource,
  service: ServiceName,
  ref: ProviderRef,
  binding: string,
  providers: Record<ServiceName, ProviderOption[]>
): string {
  const kind = serviceKind(service)
  const override = source.source.service_overrides?.[kind]
  if (override?.enabled && override.base_url) return override.base_url
  const from =
    source.service ??
    ('source_service' in source.source ? source.source.source_service : undefined) ??
    'llm'
  const url = trimUrl(source.source.base_url)
  if (serviceKind(from) === kind) return url
  const vendorUrl = trimUrl(sourceBaseUrl(source, providers))
  // The vendor's own address means "use the default"; only the generic adapter has none.
  if (!url || url === vendorUrl) return binding === 'custom' ? (ref.default_base_url ?? '') : ''
  if (kind === 'search')
    // A chat address is never a search endpoint, but a gateway's host is kept.
    return URL.canParse(url) &&
      URL.canParse(vendorUrl) &&
      new URL(url).hostname === new URL(vendorUrl).hostname
      ? ''
      : url
  const root = url.replace(REQUEST_PATHS, '')
  return kind === 'embedding' ? `${root}/embeddings` : root
}

/** An embedding entry stores the full request address, not the API root. */
function requestUrl(service: ServiceName, provider: string, url: string): string {
  if (service !== 'embedding' || !url || provider !== 'custom') return url
  return /\/(embeddings|embed)$|:(batchEmbedContents?|embedContent)$/.test(url)
    ? url
    : `${trimUrl(url)}/embeddings`
}

/** A connection entered for one entry, independent of every saved account. */
export function ownConnection(
  service: ServiceName,
  option: ProviderCatalogOption,
  values: ConnectionValues,
  discovery?: Discovery
): OwnConnection {
  const fields = connectionFields(option, values) as ConnectionValues
  return {
    ...fields,
    api_version: fields.api_version ?? '',
    binding: option.value,
    ...(service === 'search' ? { provider: option.value } : {}),
    base_url: requestUrl(service, option.value, fields.base_url),
    ...(discovery ? { discovery } : {}),
  }
}

/** A copy of the account an entry shares, to edit without touching the others. */
export function copyConnection(
  source: ProviderSource,
  service: ServiceName,
  ref: ProviderRef,
  providers: Record<ServiceName, ProviderOption[]>
): OwnConnection {
  const override = source.source.service_overrides?.[serviceKind(service)]
  const binding = (override?.enabled && override.binding) || ref.binding || source.provider
  const { name, api_key, api_version, api_format, extra_headers, app_id, proxy, discovery } =
    source.source
  return {
    name,
    binding,
    ...(service === 'search' ? { provider: binding } : {}),
    api_key,
    base_url: serviceAddress(source, service, ref, binding, providers),
    api_version: api_version ?? '',
    ...(api_format ? { api_format } : {}),
    ...(extra_headers ? { extra_headers } : {}),
    ...(app_id ? { app_id } : {}),
    ...(proxy ? { proxy } : {}),
    ...(discovery ? { discovery } : {}),
    // The browser only holds a placeholder for the key; the server copies it.
    credentials_from: source.ref,
  }
}

/** Whether a key belongs to this entry alone. */
export function ownsConnection(catalog: Catalog, source: ProviderSource | undefined): boolean {
  return Boolean(source?.service) && providerModels(catalog, source!.id).length <= 1
}

function setConnection(target: CatalogProfile, connection: OwnConnection): void {
  for (const field of CONNECTION_FIELDS) delete (target as Partial<CatalogProfile>)[field]
  Object.assign(target, connection)
}

/** Other entries that use the key stored in this profile. */
function borrowersOf(
  catalog: Catalog,
  service: ServiceName,
  profile: CatalogProfile,
  model: CatalogModel | undefined
): RegistryModelRow[] {
  return providerModels(catalog, `${service}:${profile.id}`).filter(
    row => row.profile !== profile || row.model !== (model ?? null)
  )
}

/** A search setup is its own key, so when it moves on the shared key needs a new home. */
function moveKeyOut(
  catalog: Catalog,
  service: ServiceName,
  profile: CatalogProfile,
  borrowers: RegistryModelRow[]
): void {
  const id = `${service}-profile-${randomUuid()}`
  const { display_name: _name, max_results: _results, ...shared } = structuredClone(profile)
  catalog.services[service].profiles.push({
    ...shared,
    id,
    provider_only: true,
    credentials_from: { service, profile_id: profile.id },
  })
  for (const row of borrowers) {
    const ref = { ...modelProviderRef(row.service, row.profile, row.model), profile_id: id }
    if (row.model) row.model.provider_ref = ref
    else row.profile.provider_ref = ref
  }
}

/** Accounts another entry may use too: everything but one model's private key. */
export function reusableSources(catalog: Catalog): ProviderSource[] {
  return providerRegistry(catalog).filter(
    ({ id, source, provider }) =>
      provider !== CHATGPT_PLAN_PROVIDER &&
      !('managed_by' in source && source.managed_by) &&
      !('provider_only' in source && source.provider_only && providerModels(catalog, id).length)
  )
}

/** Switch one entry to a saved account and forget the key it had to itself. */
export function shareConnection(
  catalog: Catalog,
  service: ServiceName,
  profileId: string,
  modelId: string | undefined,
  ref: ProviderRef
): void {
  const bucket = catalog.services[service]
  const profile = bucket.profiles.find(item => item.id === profileId)
  if (!profile) return
  const model = profile.models.find(item => item.id === modelId)
  const before = modelProvider(catalog, service, profile, model)
  if (model) model.provider_ref = ref
  else {
    const borrowers = borrowersOf(catalog, service, profile, model)
    if (borrowers.length) moveKeyOut(catalog, service, profile, borrowers)
    profile.provider_ref = ref
  }
  if (!before?.service || providerModels(catalog, before.id).length) return
  if (before.source !== profile) {
    bucket.profiles = bucket.profiles.filter(item => item !== before.source)
    return
  }
  const owner = providerRegistry(catalog).find(item => item.id === providerIdentity(ref))
  const name = owner?.name ?? profile.name
  if (service === 'search' && profile.display_name === profile.name) profile.display_name = name
  profile.provider_ref = ref
  setConnection(profile, {
    name,
    binding: ref.binding,
    ...(service === 'search' ? { provider: ref.binding } : {}),
    api_key: '',
    base_url: '',
    api_version: '',
  })
}

/**
 * Give one model, or one search setup, a connection nothing else uses.
 *
 * The entry keeps its IDs, because knowledge bases, conversations and fallback
 * lists point at them. When its profile's key is used by others as well, the
 * new key goes into a key-only profile beside it.
 */
export function giveOwnConnection(
  catalog: Catalog,
  service: ServiceName,
  profileId: string,
  modelId: string | undefined,
  connection: OwnConnection,
  option: ProviderOption | undefined
): void {
  const bucket = catalog.services[service]
  const profile = bucket.profiles.find(item => item.id === profileId)
  if (!profile) return
  const model = profile.models.find(item => item.id === modelId)
  const point = (id: string): ProviderRef => ({
    service,
    profile_id: id,
    binding: connection.binding,
    default_base_url: defaultBaseUrl(option, connection.api_format),
  })
  // Keep a name the user chose; one taken from the old vendor would mislead.
  const rename = (name: string) => {
    if (service === 'search' && profile.display_name === profile.name) profile.display_name = name
  }
  const current = modelProvider(catalog, service, profile, model)
  if (current && ownsConnection(catalog, current)) {
    rename(connection.name)
    setConnection(current.source as CatalogProfile, connection)
    if (model?.provider_ref && current.ref.profile_id)
      model.provider_ref = point(current.ref.profile_id)
    return
  }
  const borrowers = borrowersOf(catalog, service, profile, model)
  const alone = service === 'search' || profile.models.length === 1
  if (!alone || (borrowers.length && service !== 'search')) {
    const id = `${service}-profile-${randomUuid()}`
    bucket.profiles.push({ ...connection, id, models: [], provider_only: true })
    if (model) model.provider_ref = point(id)
    return
  }
  if (borrowers.length) moveKeyOut(catalog, service, profile, borrowers)
  rename(connection.name)
  delete profile.provider_ref
  delete profile.connection_id
  if (model) delete model.provider_ref
  setConnection(profile, connection)
}
