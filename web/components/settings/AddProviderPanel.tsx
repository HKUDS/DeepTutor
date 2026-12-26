'use client'

import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, Check, ChevronRight, Ellipsis } from 'lucide-react'
import ProviderIcon from '@/components/common/ProviderIcon'
import { formatProviderLabel, providerBadge } from '@/lib/provider-branding'
import type { ApiFormat, ServiceName } from '@/lib/model-catalog-types'
import { inputClass, selectClass } from './shared'
import { registryButton, registryPrimary } from './RegistryControls'

export type ProviderCatalogOption = { value: string; label: string; services: ServiceName[] }
export type CustomProviderInput = { name: string; base_url: string }
const FILTERS = [
  'all',
  'multi',
  'llm',
  'embedding',
  'voice',
  'search',
  'imagegen',
  'videogen',
  'custom',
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
const category = (service: ServiceName) => (service === 'tts' || service === 'stt' ? 'voice' : service)
const PROTOCOLS = {
  openai_chat: 'OpenAI Chat Completions',
  openai_responses: 'OpenAI Responses',
  anthropic: 'Anthropic Messages',
} as const
export function ProviderProtocol({
  value,
  onChange,
  formats,
}: {
  value: ApiFormat
  onChange: (value: ApiFormat) => void
  formats?: readonly string[]
}) {
  const { t } = useTranslation()
  return (
    <label className="block space-y-1.5 text-[13px] font-medium">
      <span>{t('settings.providerServices.protocol')}</span>
      <select
        className={selectClass}
        value={value}
        onChange={e => onChange(e.target.value as ApiFormat)}
      >
        {(!formats || formats.includes('auto')) && <option value="auto">{t('Auto')}</option>}
        {Object.entries(PROTOCOLS).filter(([key]) => !formats || formats.includes(key)).map(([key, label]) => (
          <option key={key} value={key}>
            {t(label)}
          </option>
        ))}
      </select>
    </label>
  )
}
export function AddProviderPanel({
  options,
  vendor,
  onVendor,
  onCreate,
  onCancel,
}: {
  options: ProviderCatalogOption[]
  vendor: string
  onVendor: (value: string) => void
  onCreate: (custom?: CustomProviderInput) => void
  onCancel: () => void
}) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const radioName = useId()
  const [filter, setFilter] = useState<string>('all')
  const [query, setQuery] = useState('')
  const [inOthers, setInOthers] = useState(false)
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')
  const custom = vendor === 'custom'
  const matching = options.map(option => ({
    ...option,
    label: formatProviderLabel(option.value, option.label, uiLanguage),
  })).filter(option => {
    const inCategory =
      filter === 'all' ||
      (filter === 'custom'
        ? option.value === 'custom'
        : option.value !== 'custom' &&
          (filter === 'multi'
            ? option.services.length > 1
            : filter === 'voice'
              ? option.services.some(s => s === 'tts' || s === 'stt')
              : option.services.includes(filter as ServiceName)))
    return (
      inCategory &&
      `${option.label} ${option.value}`.toLowerCase().includes(query.trim().toLowerCase())
    )
  })
  // Searching looks through both levels, so a known name is never hidden.
  const searching = Boolean(query.trim())
  const others = matching.filter(option => OTHER_PROVIDERS.has(option.value))
  const visible = inOthers
    ? others
    : searching
      ? matching
      : matching.filter(option => !OTHER_PROVIDERS.has(option.value))
  const showOthersRow = !inOthers && !searching && others.length > 0
  const openOthers = (open: boolean) => {
    setInOthers(open)
    setQuery('')
    onVendor('')
  }
  let validUrl = false
  try {
    const parsed = new URL(url)
    validUrl =
      ['https:', 'http:'].includes(parsed.protocol) &&
      !parsed.username &&
      !parsed.password &&
      Boolean(parsed.hostname)
  } catch {}
  return (
    <section aria-label={t('Add provider')} className="min-w-0 space-y-4">
      {inOthers ? (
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
          <h3 className="text-base font-semibold">{t('settings.providerServices.others')}</h3>
        </div>
      ) : (
        <h3 className="text-base font-semibold">{t('Add provider')}</h3>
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
        <div className="shrink-0 sm:w-44">
          <select
            aria-label={t('settings.providerServices.filter')}
            className={selectClass}
            value={filter}
            onChange={e => {
              setFilter(e.target.value)
              onVendor('')
            }}
          >
            {FILTERS.map(item => (
              <option key={item} value={item}>
                {t(`settings.providerServices.filter.${item}`)}
              </option>
            ))}
          </select>
        </div>
      </div>
      {(visible.length > 0 || showOthersRow) && (
      <div className="grid max-h-[min(30rem,52dvh)] grid-cols-[repeat(auto-fill,minmax(min(100%,17rem),1fr))] gap-1 overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)] p-1.5">
      <div role="radiogroup" aria-label={t('Provider type')} className="contents">
        {visible.map(option => {
          const isCustom = option.value === 'custom'
          const badge = providerBadge(option.value)
          const chosen = vendor === option.value
          return (
            <label
              key={option.value}
              className={`relative flex min-h-14 min-w-0 cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-left has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:-outline-offset-2 has-[:focus-visible]:outline-[var(--ring)] ${chosen ? 'bg-[var(--accent)]' : 'hover:bg-[color-mix(in_srgb,var(--accent)_60%,transparent)]'}`}
            >
              {/* Anchor the hidden radio to its row so focus cannot scroll the settings shell. */}
              <input type="radio" className="sr-only" name={radioName} value={option.value} aria-label={isCustom ? t('Custom') : option.label} checked={chosen} onChange={() => onVendor(option.value)} />
              <ProviderIcon provider={option.value} size={20} />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2">
                  <span className="truncate text-[14px] font-medium leading-5">{isCustom ? t('Custom') : option.label}</span>
                  {badge && (
                    <span className="shrink-0 rounded-full bg-[color-mix(in_srgb,var(--primary)_12%,transparent)] px-2 text-[11.5px] font-medium leading-[18px] text-[var(--primary)]">
                      {badge}
                    </span>
                  )}
                </span>
                <span className="block truncate text-[12px] leading-[18px] text-[var(--muted-foreground)]">
                  {isCustom
                    ? t('settings.providerServices.customHint')
                    : [...new Set(option.services.map(category))].map(item => t(`settings.providerServices.filter.${item}`)).join(' · ')}
                </span>
              </span>
              {chosen && <Check size={15} strokeWidth={2} className="shrink-0" />}
            </label>
          )
        })}
      </div>
      {showOthersRow && (
        <button
          type="button"
          onClick={() => openOthers(true)}
          className="flex min-h-14 min-w-0 items-center gap-3 rounded-lg px-3 py-2 text-left hover:bg-[color-mix(in_srgb,var(--accent)_60%,transparent)] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[var(--ring)]"
        >
          <Ellipsis size={20} className="shrink-0 text-[var(--muted-foreground)]" />
          <span className="min-w-0 flex-1 truncate text-[14px] font-medium leading-5">{t('settings.providerServices.others')}</span>
          <span className="shrink-0 text-[12px] text-[var(--muted-foreground)]">{others.length}</span>
          <ChevronRight size={15} className="shrink-0 text-[var(--muted-foreground)]" />
        </button>
      )}
      </div>
      )}
      {!visible.length && !showOthersRow && (
        <p role="status" className="py-3 text-[13px] text-[var(--muted-foreground)]">
          {t('settings.providerServices.noMatch')}
        </p>
      )}
      {custom && (
        <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--background)] p-4">
          <label className="block space-y-1.5 text-[13px] font-medium">
            <span>{t('settings.providerServices.name')}</span>
            <input className={inputClass} value={name} onChange={e => setName(e.target.value)} />
          </label>
          <label className="block space-y-1.5 text-[13px] font-medium">
            <span>{t('Provider URL')}</span>
            <input className={inputClass} value={url} onChange={e => setUrl(e.target.value)} />
          </label>
          {url && !validUrl && (
            <p role="status" className="text-[13px] text-red-600">
              {t('Enter a valid HTTP or HTTPS provider address.')}
            </p>
          )}
          <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
            {t('settings.providerServices.customDescription')}
          </p>
        </div>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          className={registryPrimary}
          disabled={
            !vendor ||
            !visible.some(p => p.value === vendor) ||
            (custom && (!name.trim() || !validUrl))
          }
          onClick={() =>
            onCreate(
              custom ? { name: name.trim(), base_url: url.trim() } : undefined
            )
          }
        >
          {t('Continue')}
        </button>
        <button type="button" className={registryButton} onClick={onCancel}>
          {t('Cancel')}
        </button>
      </div>
    </section>
  )
}
