'use client'

import Link from 'next/link'
import { useTranslation } from 'react-i18next'

import { settingsAnchorHref } from '@/features/settings/navigation/settings-nav'
import { useSettings } from '@/features/settings/store/SettingsStore'
import type { Catalog, ServiceName } from '@/lib/model-catalog-types'
import { searchEngine, withEngine } from '@/lib/search-engine'
import {
  flattenModels,
  modelProvider,
  stageRegistryAction,
  type RegistryModelRow,
} from '@/lib/provider-registry'
import { SettingRow, selectClass } from './shared'

/** A model as a select names it: what it is, then whose account runs it. */
export function modelRowLabel(
  catalog: Catalog,
  row: RegistryModelRow,
  t: (key: string) => string
): string {
  const provider = modelProvider(catalog, row.service, row.profile, row.model)
  return `${row.model?.name || row.model?.model} · ${provider?.name || t('Provider unavailable')}`
}

/** Which of the configured models one service uses, or the way to add the first. */
export function DefaultModelRow({
  service,
  title,
  description,
}: {
  service: ServiceName
  title: string
  description?: string
}) {
  const { t, i18n } = useTranslation()
  const { draft, catalog, providers, mutateCatalog, applying } = useSettings()
  const bucket = draft.services[service]
  const search = service === 'search'
  const rows = flattenModels(draft, [service]).filter(row => search || row.model?.model)
  const active = rows.find(
    row =>
      row.profile.id === bucket.active_profile_id &&
      (search || row.model?.id === bucket.active_model_id)
  )
  const switched =
    service === 'embedding' &&
    Boolean(catalog?.services.embedding.active_model_id) &&
    bucket.active_model_id !== catalog.services.embedding.active_model_id

  const label = (row: RegistryModelRow) => {
    if (row.model) return modelRowLabel(draft, row, t)
    const provider = modelProvider(draft, service, row.profile, row.model)
    const name = row.profile.display_name || row.profile.name || provider?.name || ''
    const language = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
    return withEngine(name, searchEngine(row.profile, provider, providers.search, language))
  }

  return (
    <SettingRow
      title={title}
      description={switched ? t('quickSetup.model.embeddingSwitch') : description}
      control={
        rows.length ? (
          <select
            aria-label={title}
            className={`${selectClass} min-w-[16rem] max-w-full py-1.5 text-[13px]`}
            disabled={applying}
            value={active?.key ?? ''}
            onChange={event => {
              const row = rows.find(item => item.key === event.target.value)
              if (!row) return
              mutateCatalog(next =>
                stageRegistryAction(next, {
                  kind: 'default',
                  service,
                  profile_id: row.profile.id,
                  model_id: row.model?.id,
                })
              )
            }}
          >
            {!active && (
              <option value="" disabled>
                {t('Not configured')}
              </option>
            )}
            {rows.map(row => (
              <option key={row.key} value={row.key}>
                {label(row)}
              </option>
            ))}
          </select>
        ) : (
          <Link
            href={`${settingsAnchorHref(service)}?add=1&service=${service}`}
            className="text-[13px] underline underline-offset-4 transition-colors hover:text-[var(--muted-foreground)]"
          >
            {t(search ? 'Add search configuration' : 'Add model')}
          </Link>
        )
      }
    />
  )
}
