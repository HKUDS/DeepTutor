'use client'

import { Loader2, RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useSettings, type ServiceName } from '@/features/settings/store/SettingsStore'
import { discoveredModelsEdit, missingDiscoveredModelIds } from '@/lib/discovered-model-sync'
import type { CatalogProfile } from '@/lib/model-catalog-types'
import { serviceOption } from '@/lib/provider-catalog'
import type { ProviderSource } from '@/lib/provider-registry'
import { registryButton } from './RegistryControls'

/**
 * Add every model the provider's own listing classified for this service.
 *
 * A provider that routes many models through one endpoint lists them all, but
 * only the rows the user picked by hand reach the chat model selector. This
 * offers the rest in one step. It is shown only for a saved provider with a
 * connected listing and something left to add; the edit goes through the same
 * registry save as a manually added model, so existing rows, their overrides
 * and the default model stay as they are.
 */
export function DiscoveredModelsSync({
  service,
  profile,
  provider,
}: {
  service: ServiceName
  profile: CatalogProfile
  provider: ProviderSource | undefined
}) {
  const { t } = useTranslation()
  const { catalog, providers, connectionTargets, applying, saveRegistry } = useSettings()
  const missing = missingDiscoveredModelIds(profile, provider?.source.discovery, service)
  // A provider still being created has no live profile for the registry save
  // to merge into; the Add model flow already offers its listing.
  const saved = Boolean(catalog.services[service]?.profiles.some(item => item.id === profile.id))
  if (
    !provider ||
    !saved ||
    profile.read_only ||
    profile.managed_by ||
    profile.provider_only ||
    !missing.length
  ) {
    return null
  }
  const sync = () => {
    const edit = discoveredModelsEdit({
      service,
      profileId: profile.id,
      existingModels: profile.models,
      option: serviceOption(providers, connectionTargets, service, provider.provider),
      provider,
    })
    if (edit) void saveRegistry(edit)
  }
  return (
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <button type="button" disabled={applying} onClick={sync} className={registryButton}>
        {applying ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
        {t('settings.modelConnection.syncDiscovered', { count: missing.length })}
      </button>
      <span className="text-[12px] leading-relaxed text-[var(--muted-foreground)]">
        {t('settings.modelConnection.syncDiscoveredHint')}
      </span>
    </div>
  )
}
