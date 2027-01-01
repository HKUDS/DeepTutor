'use client'

import Link from 'next/link'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import ProviderIcon from '@/components/common/ProviderIcon'
import { useSettings } from '@/features/settings/store/SettingsStore'
import { clearWindow, hasManualWindow } from '@/lib/context-window-settings'
import type { Catalog } from '@/lib/model-catalog-types'
import {
  copyConnection,
  giveOwnConnection,
  ownConnection,
  ownsConnection,
  reusableSources,
  shareConnection,
  type OwnConnection,
} from '@/lib/own-connection'
import { CHATGPT_PLAN_PROVIDER } from '@/lib/chatgpt-plan'
import { formatConfiguredProviderName } from '@/lib/provider-branding'
import {
  newConnectionValues,
  providerCatalog,
  serviceOption,
  sourceOption,
  sourceValues,
  type ProviderCatalogOption,
} from '@/lib/provider-catalog'
import {
  modelProvider,
  modelProviderRef,
  providerAdapter,
  providerModels,
  providerServiceSupport,
  updateProvider,
  type ProviderSource,
  type RegistryModelRow,
} from '@/lib/provider-registry'
import { ConnectionFields } from './ConnectionFields'
import { ProviderPicker } from './ProviderPicker'
import { registryButton } from './RegistryControls'
import { subPanelClass } from './shared'

const linkClass =
  'text-[13px] text-[var(--muted-foreground)] underline decoration-[var(--border)] underline-offset-4 transition-colors hover:text-[var(--foreground)]'

/**
 * Which vendor and key one entry uses.
 *
 * A key of its own is edited in place. A shared one is only shown, because
 * changing it here would change every other model behind it; the entry can take
 * a copy and go its own way instead.
 */
export function ModelConnection({ row, managed }: { row: RegistryModelRow; managed: boolean }) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const { draft, providers, connectionTargets, mutateCatalog } = useSettings()
  const [changing, setChanging] = useState(false)
  const { service, profile, model } = row
  const source = modelProvider(draft, service, profile, model)
  const sharedWith = source ? Math.max(0, providerModels(draft, source.id).length - 1) : 0
  // A key entered on this page is edited here, also when several models came with it.
  const own = ownsConnection(draft, source) || source?.source === profile
  const option = source && sourceOption(source, providers)
  const declared = (item: ProviderSource) =>
    providerServiceSupport(item, service, connectionTargets, providers).enabled

  const setOwn = (connection: OwnConnection, vendorChanged: boolean) =>
    mutateCatalog(next => {
      giveOwnConnection(
        next,
        service,
        profile.id,
        model?.id,
        connection,
        serviceOption(providers, connectionTargets, service, connection.binding ?? '')
      )
      if (vendorChanged) forgetWindow(next)
    })
  /** A detected window belongs to the vendor being left behind. */
  const forgetWindow = (catalog: Catalog) => {
    const entry = catalog.services[service].profiles
      .find(item => item.id === profile.id)
      ?.models.find(item => item.id === model?.id)
    if (service === 'llm' && entry && !hasManualWindow(entry)) clearWindow(entry)
  }
  const pickVendor = (picked: ProviderCatalogOption) => {
    const values = newConnectionValues(
      picked,
      picked.value === 'custom' ? '' : picked.label,
      uiLanguage
    )
    setOwn(ownConnection(service, picked, values), true)
    setChanging(false)
  }
  const pickSaved = (picked: ProviderSource) => {
    const ref = providerAdapter(picked, service, connectionTargets, providers)
    mutateCatalog(next => {
      shareConnection(next, service, profile.id, model?.id, ref)
      forgetWindow(next)
    })
    setChanging(false)
  }

  const name = source
    ? formatConfiguredProviderName(source.provider, source.name, uiLanguage)
    : t('Provider unavailable')
  return (
    <section
      aria-label={t('settings.modelConnection.title')}
      className={`space-y-4 p-4 ${subPanelClass}`}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="flex min-w-0 flex-1 items-center gap-2.5">
          <ProviderIcon provider={source?.provider ?? 'custom'} size={18} />
          <span className="min-w-0">
            <span className="block break-words text-[14px] font-medium">{name}</span>
            <span className="block text-[12.5px] text-[var(--muted-foreground)]">
              {t(
                managed
                  ? 'settings.modelConnection.signedIn'
                  : own && !sharedWith
                    ? 'settings.modelConnection.own'
                    : sharedWith
                      ? 'settings.modelConnection.shared'
                      : 'settings.modelConnection.saved',
                { count: sharedWith }
              )}
            </span>
          </span>
        </span>
        {!managed && (
          <button
            type="button"
            aria-expanded={changing}
            onClick={() => setChanging(open => !open)}
            className={registryButton}
          >
            {t(changing ? 'Cancel' : 'settings.modelConnection.change')}
          </button>
        )}
      </div>
      {changing ? (
        <ProviderPicker
          options={providerCatalog(providers, connectionTargets, uiLanguage, service).filter(
            option => option.value !== CHATGPT_PLAN_PROVIDER
          )}
          onPick={pickVendor}
          saved={reusableSources(draft).filter(item => item.id !== source?.id && declared(item))}
          onSaved={pickSaved}
        />
      ) : (
        source &&
        option &&
        !managed &&
        own && (
          <ConnectionFields
            provider={source.provider}
            service={source.service ?? service}
            option={option}
            value={sourceValues(source, option)}
            onChange={patch =>
              mutateCatalog(next => {
                for (const [field, value] of Object.entries(patch))
                  updateProvider(next, source.ref, field, value)
              })
            }
          />
        )
      )}
      {source && !changing && !managed && (!own || sharedWith > 0) && (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <button
            type="button"
            onClick={() =>
              setOwn(
                copyConnection(
                  source,
                  service,
                  modelProviderRef(service, profile, model),
                  providers
                ),
                false
              )
            }
            className={linkClass}
          >
            {t('settings.modelConnection.separate')}
          </button>
          {!own && (
            <Link
              href={`/settings/quick-setup?provider=${encodeURIComponent(source.id)}`}
              className={linkClass}
            >
              {t('settings.modelConnection.editShared')}
            </Link>
          )}
        </div>
      )}
      {source && !changing && !declared(source) && (
        <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
          {t(
            service === 'search'
              ? 'settings.serviceConfig.unsupportedSearch'
              : service === 'videogen'
                ? 'settings.serviceConfig.video'
                : 'settings.serviceConfig.providers'
          )}
        </p>
      )}
    </section>
  )
}
