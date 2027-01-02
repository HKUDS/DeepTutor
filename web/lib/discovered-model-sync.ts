import type {
  CatalogModel,
  CatalogProfile,
  Discovery,
  ProviderOption,
  ServiceName,
} from './model-catalog-types'
import { newCatalogModel, serviceKind } from './provider-catalog'
import type { ProviderSource, RegistryEdit } from './provider-registry'

/**
 * Model IDs a connected listing classified for one service, once each.
 *
 * Only models the discovery result assigns to this service are offered, the
 * same set the Add model picker accepts. Rows it leaves unsorted are not added
 * on a guess, and a stale or failed probe adds nothing.
 */
export function discoveredModelIds(
  discovery: Discovery | undefined,
  service: ServiceName
): string[] {
  if (discovery?.status !== 'connected') return []
  const kind = serviceKind(service)
  const ids = (discovery.models ?? [])
    .filter(model => model.services?.includes(kind))
    .map(model => String(model.id ?? '').trim())
    .filter(Boolean)
  return [...new Set(ids)]
}

/** Classified IDs this provider cannot use yet; blank placeholders are not saved models. */
export function missingDiscoveredModelIds(
  profile: Pick<CatalogProfile, 'models'>,
  discovery: Discovery | undefined,
  service: ServiceName
): string[] {
  const saved = new Set(
    (profile.models ?? []).map(model => String(model.model ?? '').trim()).filter(Boolean)
  )
  return discoveredModelIds(discovery, service).filter(id => !saved.has(id))
}

/**
 * One registry edit that adds every missing classified model to an existing
 * provider, or `null` when there is nothing to add.
 *
 * The listing describes the provider that produced it, so new rows inherit
 * that provider's reference and take the same defaults as adding a model by
 * hand (`newCatalogModel`): the ID as display name, and the deployment's
 * context window when the listing reported one. Existing rows, their names,
 * overrides and the active model are never touched; a blank placeholder row
 * is filled first, exactly like the Add model flow.
 */
export function discoveredModelsEdit({
  service,
  profileId,
  existingModels,
  option,
  provider,
}: {
  service: ServiceName
  profileId: string
  existingModels: readonly CatalogModel[]
  option: ProviderOption | undefined
  provider: ProviderSource
}): RegistryEdit | null {
  const discovery = provider.source.discovery
  const saved = new Set(
    existingModels.map(model => String(model.model ?? '').trim()).filter(Boolean)
  )
  const missing = discoveredModelIds(discovery, service).filter(id => !saved.has(id))
  if (!missing.length) return null

  const blanks = existingModels.filter(
    model => !model.managed_by && !String(model.model ?? '').trim()
  )
  const models = missing.map((id, index) => {
    const created = newCatalogModel(service, id, option, provider.source)
    const blank = blanks[index]
    return {
      ...created,
      ...(blank ? { id: blank.id } : {}),
      provider_ref: blank?.provider_ref ?? provider.ref,
    }
  })
  return { kind: 'model', service, profile_id: profileId, models }
}
