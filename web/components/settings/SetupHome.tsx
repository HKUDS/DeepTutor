'use client'

import Link from 'next/link'
import { useState } from 'react'
import { ArrowRight, CheckCircle2, Pencil, Plus, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import ProviderIcon from '@/components/common/ProviderIcon'
import Tooltip from '@/shared/ui/Tooltip'
import { useSettings } from '@/features/settings/store/SettingsStore'
import type { ServiceName } from '@/lib/model-catalog-types'
import { MODEL_SERVICE_PAGES } from '@/lib/model-settings'
import { formatConfiguredProviderName } from '@/lib/provider-branding'
import {
  flattenModels,
  modelProvider,
  providerModels,
  type ProviderSource,
} from '@/lib/provider-registry'
import { SETUP_SERVICES } from './SetupModelStep'
import { registryButton, registryPrimary } from './RegistryControls'

const iconButton =
  'inline-flex size-9 shrink-0 items-center justify-center rounded-lg text-[var(--muted-foreground)] outline-none transition-colors hover:bg-[var(--accent)] hover:text-[var(--foreground)] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:opacity-40'
const listClass =
  'divide-y divide-[color-mix(in_srgb,var(--border)_65%,transparent)] rounded-xl border border-[var(--border)] bg-[var(--background)]'

/** What is set up, and every way to add to it. */
export function SetupHome({
  services,
  sources,
  finished,
  onAdd,
  onService,
  onModels,
  onEdit,
}: {
  services: ServiceName[]
  sources: ProviderSource[]
  /** Just came out of the guided steps. */
  finished: boolean
  onAdd: () => void
  onService: (service: ServiceName) => void
  onModels: (source: ProviderSource) => void
  onEdit: (source: ProviderSource) => void
}) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const { catalog, saveRegistry, applying } = useSettings()
  const [removing, setRemoving] = useState<string | null>(null)
  const sourceName = (source: ProviderSource) =>
    formatConfiguredProviderName(source.provider, source.name, uiLanguage)
  const inUse = (service: ServiceName) => {
    const bucket = catalog.services[service]
    const row = flattenModels(catalog, [service]).find(
      item =>
        item.profile.id === bucket.active_profile_id &&
        (service === 'search' || (item.model?.id === bucket.active_model_id && item.model?.model))
    )
    if (!row) return null
    const source = modelProvider(catalog, service, row.profile, row.model)
    return {
      name: row.model?.name || row.model?.model || row.profile.display_name || row.profile.name,
      provider: source ? sourceName(source) : '',
      icon: source?.provider,
    }
  }
  const chatReady = Boolean(inUse('llm'))

  const remove = async (source: ProviderSource) => {
    const ok = await saveRegistry({
      kind: 'provider',
      ref: source.ref,
      delete: true,
      cascade: true,
    })
    if (ok) setRemoving(null)
  }

  return (
    <div className="space-y-7">
      {chatReady && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/35 bg-[color-mix(in_srgb,#10b981_5%,var(--background))] px-4 py-3"
        >
          <span className="flex min-w-0 items-center gap-2 text-[13.5px] font-medium">
            <CheckCircle2 size={17} className="shrink-0 text-emerald-600 dark:text-emerald-400" />
            {t(finished ? 'quickSetup.home.finished' : 'quickSetup.home.ready')}
          </span>
          <Link href="/chat" className={registryPrimary}>
            {t('quickSetup.action.startChat')}
            <ArrowRight size={14} />
          </Link>
        </div>
      )}
      <section className="space-y-2.5">
        <h2 className="text-[14px] font-semibold tracking-tight">{t('quickSetup.home.models')}</h2>
        <ul className={listClass}>
          {services.map(service => {
            const current = inUse(service)
            const title = t(SETUP_SERVICES[service].title)
            return (
              <li
                key={service}
                className="flex min-h-14 items-center gap-4 px-4 py-2 text-[13.5px]"
              >
                <span className="w-24 shrink-0 font-medium sm:w-32">{title}</span>
                {current ? (
                  <span className="flex min-w-0 flex-1 items-center gap-2">
                    <ProviderIcon provider={current.icon} size={15} />
                    <span className="min-w-0 truncate">{current.name}</span>
                    {current.provider !== current.name && (
                      <span className="hidden min-w-0 truncate text-[12.5px] text-[var(--muted-foreground)] sm:inline">
                        {current.provider}
                      </span>
                    )}
                  </span>
                ) : (
                  <span className="min-w-0 flex-1 text-[13px] text-[var(--muted-foreground)]">
                    {t(service === 'llm' ? 'quickSetup.home.required' : 'Not configured')}
                  </span>
                )}
                {current ? (
                  <Link
                    href={MODEL_SERVICE_PAGES[service].path}
                    aria-label={`${t('quickSetup.home.manage')} · ${title}`}
                    className="shrink-0 text-[13px] text-[var(--muted-foreground)] underline decoration-[var(--border)] underline-offset-4 hover:text-[var(--foreground)]"
                  >
                    {t('quickSetup.home.manage')}
                  </Link>
                ) : (
                  <button
                    type="button"
                    disabled={applying}
                    aria-label={`${t('Configure')} · ${title}`}
                    onClick={() => onService(service)}
                    className={registryButton}
                  >
                    {t('Configure')}
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      </section>
      <section className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-[14px] font-semibold tracking-tight">
            {t('quickSetup.home.providers')}
          </h2>
          <button type="button" disabled={applying} onClick={onAdd} className={registryButton}>
            <Plus size={14} />
            {t('Add provider')}
          </button>
        </div>
        <ul className={listClass}>
          {sources.map(source => {
            const used = providerModels(catalog, source.id)
            const managed = 'managed_by' in source.source && Boolean(source.source.managed_by)
            const kinds = services.filter(service =>
              used.some(row => (row.service === 'task' ? 'llm' : row.service) === service)
            )
            const names = used.map(
              row =>
                row.model?.name || row.model?.model || row.profile.display_name || row.profile.name
            )
            const name = sourceName(source)
            return (
              <li key={source.id} className="px-4 py-2.5">
                <div className="flex items-center gap-3">
                  <ProviderIcon provider={source.provider} size={20} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[14px] font-medium">{name}</span>
                    <span className="block truncate text-[12px] text-[var(--muted-foreground)]">
                      {kinds.length
                        ? `${kinds.map(service => t(SETUP_SERVICES[service].title)).join(' · ')} · ${t('{{count}} configured models', { count: used.length })}`
                        : t('quickSetup.home.unused')}
                    </span>
                  </span>
                  <button
                    type="button"
                    disabled={applying}
                    aria-label={`${t('quickSetup.home.chooseModels')} · ${name}`}
                    onClick={() => onModels(source)}
                    className={registryButton}
                  >
                    {t('quickSetup.home.chooseModels')}
                  </button>
                  <Tooltip label={t('Edit')} side="top">
                    <button
                      type="button"
                      disabled={applying}
                      aria-label={`${t('Edit')} · ${name}`}
                      onClick={() => onEdit(source)}
                      className={iconButton}
                    >
                      <Pencil size={15} />
                    </button>
                  </Tooltip>
                  {!managed && (
                    <Tooltip label={t('Remove provider')} side="top">
                      <button
                        type="button"
                        disabled={applying}
                        aria-expanded={removing === source.id}
                        aria-label={`${t('Remove provider')} · ${name}`}
                        onClick={() =>
                          setRemoving(current => (current === source.id ? null : source.id))
                        }
                        className={iconButton}
                      >
                        <Trash2 size={15} />
                      </button>
                    </Tooltip>
                  )}
                </div>
                {removing === source.id && (
                  <div
                    role="alertdialog"
                    aria-label={t('Remove provider')}
                    className="mt-2.5 rounded-xl border border-red-500/30 bg-red-500/[0.05] p-3.5 text-[13px] leading-relaxed"
                  >
                    <p>
                      {names.length
                        ? t('quickSetup.home.removeWithModels', {
                            provider: name,
                            count: names.length,
                          })
                        : t('quickSetup.home.removeUnused', { provider: name })}
                    </p>
                    {names.length > 0 && (
                      <p className="mt-1 break-words text-[var(--muted-foreground)]">
                        {names.join(' · ')}
                      </p>
                    )}
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={applying}
                        onClick={() => void remove(source)}
                        className={`${registryButton} border-red-500/40 text-red-600 dark:text-red-400`}
                      >
                        {t('Remove provider')}
                      </button>
                      <button
                        type="button"
                        disabled={applying}
                        onClick={() => setRemoving(null)}
                        className={registryButton}
                      >
                        {t('Cancel')}
                      </button>
                    </div>
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      </section>
    </div>
  )
}
