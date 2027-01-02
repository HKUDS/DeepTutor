'use client'

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, ChevronRight, Ellipsis } from 'lucide-react'
import ProviderIcon from '@/components/common/ProviderIcon'
import {
  formatConfiguredProviderName,
  formatProviderLabel,
  providerBadge,
} from '@/lib/provider-branding'
import type { ServiceName } from '@/lib/model-catalog-types'
import type { ProviderCatalogOption } from '@/lib/provider-catalog'
import type { ProviderSource } from '@/lib/provider-registry'
import { registryButton } from './RegistryControls'
import { inputClass, selectClass } from './shared'

const FILTERS = [
  'all',
  'multi',
  'llm',
  'embedding',
  'voice',
  'search',
  'imagegen',
  'videogen',
] as const
/** Small relays, listed one level down under "Others". */
const OTHER_PROVIDERS = new Set([
  'unifically',
  'y_api',
  'llmtr',
  'cloudgpu',
  'runcrate',
  'standardcompute',
  'cheaperinference',
  'api_route',
  'futureinfra',
  'onomeo',
  'sidehop',
])
/** The category a service is filed under; both voice services share one. */
const category = (service: ServiceName) =>
  service === 'tts' || service === 'stt' ? 'voice' : service

const tileClass =
  'flex min-h-14 min-w-0 items-center gap-3 rounded-lg px-3 py-2 text-left outline-none transition-colors hover:bg-[color-mix(in_srgb,var(--accent)_60%,transparent)] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50'

/** The vendor grid. Picking one is the whole step, so a tile acts right away. */
export function ProviderPicker({
  options,
  onPick,
  saved = [],
  onSaved,
  configured,
  filterable = false,
  disabled = false,
}: {
  options: ProviderCatalogOption[]
  onPick: (option: ProviderCatalogOption) => void
  /** Accounts that already work here, so no new key is needed. */
  saved?: ProviderSource[]
  onSaved?: (source: ProviderSource) => void
  /** Vendors that already have a saved account. */
  configured?: ReadonlySet<string>
  /** Offer the service filter; pointless when the list serves one service. */
  filterable?: boolean
  disabled?: boolean
}) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const [filter, setFilter] = useState<string>('all')
  const [query, setQuery] = useState('')
  const [inOthers, setInOthers] = useState(false)
  const matching = options
    .map(option => ({
      option,
      label:
        option.value === 'custom'
          ? t('Custom')
          : formatProviderLabel(option.value, option.label, uiLanguage),
    }))
    .filter(({ option, label }) => {
      const inCategory =
        filter === 'all' ||
        (filter === 'multi'
          ? option.services.length > 1
          : option.services.some(service => category(service) === filter))
      return (
        inCategory && `${label} ${option.value}`.toLowerCase().includes(query.trim().toLowerCase())
      )
    })
  // Searching looks through both levels, so a known name is never hidden.
  const searching = Boolean(query.trim())
  const others = matching.filter(({ option }) => OTHER_PROVIDERS.has(option.value))
  const visible = inOthers
    ? others
    : searching
      ? matching
      : matching.filter(({ option }) => !OTHER_PROVIDERS.has(option.value))
  const showOthersRow = !inOthers && !searching && others.length > 0
  const openOthers = (open: boolean) => {
    setInOthers(open)
    setQuery('')
  }
  return (
    <div className="min-w-0 space-y-3">
      {saved.length > 0 && !inOthers && (
        <div className="space-y-2 pb-1">
          <p className="text-[13px] font-medium">{t('settings.providerPicker.saved')}</p>
          <div className="flex flex-wrap gap-2">
            {saved.map(source => (
              <button
                key={source.id}
                type="button"
                disabled={disabled}
                onClick={() => onSaved?.(source)}
                className={registryButton}
              >
                <ProviderIcon provider={source.provider} size={15} />
                {formatConfiguredProviderName(source.provider, source.name, uiLanguage)}
              </button>
            ))}
          </div>
          <p className="pt-1.5 text-[13px] font-medium">{t('settings.providerPicker.another')}</p>
        </div>
      )}
      {inOthers && (
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            autoFocus
            aria-label={t('Back')}
            className="-ml-1.5 inline-flex size-7 items-center justify-center rounded-md text-[var(--muted-foreground)] transition-colors hover:bg-[var(--accent)] hover:text-[var(--foreground)]"
            onClick={() => openOthers(false)}
          >
            <ArrowLeft size={16} />
          </button>
          <h3 className="text-[14px] font-semibold">{t('settings.providerServices.others')}</h3>
        </div>
      )}
      <div className="flex flex-col gap-2 sm:flex-row">
        <input
          type="search"
          className={`${inputClass} min-w-0 flex-1`}
          value={query}
          aria-label={t('settings.providerServices.search')}
          placeholder={t('settings.providerServices.search')}
          onChange={e => setQuery(e.target.value)}
        />
        {filterable && (
          <div className="shrink-0 sm:w-44">
            <select
              aria-label={t('settings.providerServices.filter')}
              className={selectClass}
              value={filter}
              onChange={e => setFilter(e.target.value)}
            >
              {FILTERS.map(item => (
                <option key={item} value={item}>
                  {t(`settings.providerServices.filter.${item}`)}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>
      {visible.length > 0 || showOthersRow ? (
        <div
          role="group"
          aria-label={t('Provider type')}
          className="grid max-h-[min(30rem,52dvh)] grid-cols-[repeat(auto-fill,minmax(min(100%,17rem),1fr))] gap-1 overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)] p-1.5"
        >
          {visible.map(({ option, label }) => {
            const badge = providerBadge(option.value)
            return (
              <button
                key={option.value}
                type="button"
                disabled={disabled}
                onClick={() => onPick(option)}
                className={tileClass}
              >
                <ProviderIcon provider={option.value} size={20} />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-2">
                    <span className="line-clamp-2 break-words text-[14px] font-medium leading-5">{label}</span>
                    {badge && (
                      <span className="shrink-0 rounded-full bg-[color-mix(in_srgb,var(--primary)_12%,transparent)] px-2 text-[11.5px] font-medium leading-[18px] text-[var(--primary)]">
                        {badge}
                      </span>
                    )}
                  </span>
                  <span className="block truncate text-[12px] leading-[18px] text-[var(--muted-foreground)]">
                    {option.value === 'custom'
                      ? t('settings.providerServices.customHint')
                      : [...new Set(option.services.map(category))]
                          .map(item => t(`settings.providerServices.filter.${item}`))
                          .join(' · ')}
                  </span>
                </span>
                {configured?.has(option.value) && (
                  <span className="shrink-0 text-[12px] text-[var(--muted-foreground)]">
                    {t('Configured')}
                  </span>
                )}
              </button>
            )
          })}
          {showOthersRow && (
            <button type="button" onClick={() => openOthers(true)} className={tileClass}>
              <Ellipsis size={20} className="shrink-0 text-[var(--muted-foreground)]" />
              <span className="min-w-0 flex-1 truncate text-[14px] font-medium leading-5">
                {t('settings.providerServices.others')}
              </span>
              <span className="shrink-0 text-[12px] text-[var(--muted-foreground)]">
                {others.length}
              </span>
              <ChevronRight size={15} className="shrink-0 text-[var(--muted-foreground)]" />
            </button>
          )}
        </div>
      ) : (
        <p role="status" className="py-3 text-[13px] text-[var(--muted-foreground)]">
          {t('settings.providerServices.noMatch')}
        </p>
      )}
    </div>
  )
}
