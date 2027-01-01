'use client'

import { useId, useState, type ReactNode } from 'react'
import { ExternalLink, Eye, EyeOff, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { ApiFormat, ProviderOption, ServiceName } from '@/lib/model-catalog-types'
import { defaultBaseUrl, type ConnectionValues } from '@/lib/provider-catalog'
import { findQuickPreset, keyPageUrl, regionOfUrl, regionUrl } from '@/lib/quick-setup-presets'
import { CodeBuddyAuthCard } from './CodeBuddyAuthCard'
import { CodexOAuthCard } from './CodexOAuthCard'
import { GitHubCopilotAuthCard } from './GitHubCopilotAuthCard'
import { RegistryField } from './RegistryControls'
import { inputClass, selectClass, stringifyExtraHeaders, subPanelClass } from './shared'

const SPONSOR_LINKS: Readonly<Record<string, { site: string; keyUrl: string; docsUrl: string }>> = {
  modelgo: {
    site: 'ModelGo website',
    keyUrl:
      'https://modelgo.ai/?utm_source=deeptutor&utm_medium=sponsorship&utm_content=app&campaign_id=deeptutor&ad_group_id=app01',
    docsUrl:
      'https://modelgo.ai/docs/quickstart/quickstart/?utm_source=deeptutor&utm_medium=sponsorship&utm_content=app&campaign_id=deeptutor&ad_group_id=app02',
  },
  modelflare: {
    site: 'Modelflare website',
    keyUrl: 'https://modelflare.dev/sign-up?utm_source=github&utm_campaign=deeptutor',
    docsUrl: 'https://docs.modelflare.dev/quickstart/?utm_source=github&utm_campaign=deeptutor',
  },
}
const PROTOCOLS = {
  auto: 'Auto',
  openai_chat: 'OpenAI Chat Completions',
  openai_responses: 'OpenAI Responses',
  anthropic: 'Anthropic Messages',
} as const
const linkClass =
  'inline-flex items-center gap-1 text-[13px] text-[var(--muted-foreground)] underline decoration-[var(--border)] underline-offset-4 transition-colors hover:text-[var(--foreground)]'
const hintClass = 'text-[13px] leading-relaxed text-[var(--muted-foreground)]'

/** The placeholder the server sends instead of a stored key. */
const isStored = (key: string) => key === '***'

function KeyField({
  label,
  value,
  onChange,
  disabled,
  autoFocus,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  disabled?: boolean
  autoFocus?: boolean
}) {
  const { t } = useTranslation()
  const id = useId()
  const [shown, setShown] = useState(false)
  const revealable = Boolean(value) && !isStored(value)
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-[13px] font-medium">
        {label}
      </label>
      <div className="relative">
        <input
          id={id}
          type={shown && revealable ? 'text' : 'password'}
          disabled={disabled}
          autoFocus={autoFocus}
          autoComplete="off"
          value={value}
          placeholder={t('quickSetup.placeholder.apiKey')}
          onChange={e => onChange(e.target.value)}
          className={`${inputClass} pr-10 font-mono text-[13px] placeholder:font-sans`}
        />
        {revealable && (
          <button
            type="button"
            aria-label={shown ? t('Hide') : t('quickSetup.action.showKey')}
            onClick={() => setShown(current => !current)}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
          >
            {shown ? <EyeOff size={15} /> : <Eye size={15} />}
          </button>
        )}
      </div>
      {Boolean(value) && (
        <button
          type="button"
          disabled={disabled}
          onClick={() => onChange('')}
          className="inline-flex items-center gap-1 text-[12px] text-red-600 transition-opacity hover:underline disabled:opacity-50 dark:text-red-400"
        >
          <Trash2 size={12} />
          {t('settings.provider.clearApiKey')}
        </button>
      )}
    </div>
  )
}

/** The account card of a vendor that signs in instead of taking a key. */
export function ProviderSignIn({ provider }: { provider: string }) {
  if (provider === 'openai_codex') return <CodexOAuthCard />
  if (provider === 'github_copilot') return <GitHubCopilotAuthCard />
  if (provider === 'codebuddy') return <CodeBuddyAuthCard />
  return null
}

/**
 * Everything one connection needs, for a saved account and a one-off key alike.
 *
 * Controlled: it never saves or tests. The key comes first because most vendors
 * need nothing else; a vendor without a default address asks for it alongside.
 */
export function ConnectionFields({
  provider,
  service,
  option,
  value,
  onChange,
  disabled = false,
  autoFocus = false,
  advanced,
}: {
  provider: string
  /** Whose endpoint this is. A search or embedding key is not a chat account. */
  service: ServiceName
  option: ProviderOption | undefined
  value: ConnectionValues
  onChange: (patch: Partial<ConnectionValues>) => void
  disabled?: boolean
  autoFocus?: boolean
  /** Extra controls for the advanced panel. */
  advanced?: ReactNode
}) {
  const { t } = useTranslation()
  const preset = findQuickPreset(provider)
  const apiFormat = value.api_format || (option?.default_api_format as ApiFormat) || 'auto'
  const fallbackUrl = defaultBaseUrl(option, apiFormat)
  // A region is its own platform; protocols and services only change the path.
  const region = regionOfUrl(preset, value.base_url || fallbackUrl)
  const regions = region && preset?.regions
  const usesDefaultUrl = !value.base_url || value.base_url === fallbackUrl || Boolean(region)
  const keys = Array.isArray(value.api_key) ? (value.api_key as string[]) : null
  const hasKey = keys ? keys.some(Boolean) : Boolean(value.api_key)
  const sponsor = Object.hasOwn(SPONSOR_LINKS, provider) ? SPONSOR_LINKS[provider] : undefined
  const keyUrl =
    !hasKey && usesDefaultUrl && !sponsor
      ? (region?.keyUrl ?? keyPageUrl(provider))
      : undefined
  const custom = provider.startsWith('custom')
  const signedIn = option?.auth_mode === 'oauth'
  const takesKey = signedIn
    ? provider === 'codebuddy'
    : option?.requires_api_key !== false || hasKey
  const takesUrl =
    !signedIn &&
    provider !== 'edge' &&
    (service !== 'search' || option?.requires_base_url || Boolean(value.base_url))
  const isLanguage = service === 'llm' || service === 'task'
  const protocols = isLanguage && option?.api_formats?.length !== 0
  return (
    <div className="space-y-5">
      <ProviderSignIn provider={provider} />
      {custom && (
        <RegistryField
          label={t('settings.providerServices.name')}
          value={value.name}
          disabled={disabled}
          onChange={name => onChange({ name })}
        />
      )}
      {regions && (
        <div className="space-y-1.5">
          <span className="block text-[13px] font-medium">{t('quickSetup.step2.regionLabel')}</span>
          <div className="flex flex-wrap gap-2">
            {regions.map(item => (
              <button
                key={item.id}
                type="button"
                disabled={disabled}
                aria-pressed={item.id === region?.id}
                // The key belongs to the other platform, so it goes with the region.
                onClick={() =>
                  item.id !== region?.id &&
                  onChange({
                    base_url: regionUrl(item, value.base_url || fallbackUrl),
                    api_key: '',
                  })
                }
                className={`rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                  item.id === region?.id
                    ? 'border-[var(--foreground)] bg-[color-mix(in_srgb,var(--foreground)_5%,var(--background))] text-[var(--foreground)]'
                    : 'border-[var(--border)] bg-[var(--background)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                }`}
              >
                {t(item.labelKey)}
              </button>
            ))}
          </div>
          <p className={hintClass}>{t('quickSetup.step2.regionHint')}</p>
        </div>
      )}
      {(takesKey || takesUrl) && (
        <div
          className={`grid gap-x-5 gap-y-4 ${takesKey && takesUrl ? 'lg:grid-cols-2' : 'max-w-xl'}`}
        >
          {takesKey && (
            <div className="space-y-3">
              {keys ? (
                keys.map((key, index) => (
                  <KeyField
                    key={index}
                    label={t('API key {{number}}', { number: index + 1 })}
                    value={key}
                    disabled={disabled}
                    onChange={next =>
                      onChange({
                        api_key: keys.map((item, i) =>
                          i === index ? next : item
                        ) as unknown as string,
                      })
                    }
                  />
                ))
              ) : (
                <KeyField
                  label={t(
                    provider === 'volcengine_speech' && value.app_id
                      ? 'Speech access token'
                      : 'API key'
                  )}
                  value={value.api_key}
                  disabled={disabled}
                  autoFocus={autoFocus && !custom}
                  onChange={api_key => onChange({ api_key })}
                />
              )}
              {sponsor && (
                <p className={hintClass}>
                  {t('Get an API key:')}{' '}
                  <a
                    href={sponsor.keyUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="text-[var(--primary)] underline underline-offset-4"
                  >
                    {t(sponsor.site)}
                  </a>
                </p>
              )}
              {keyUrl && (
                <a href={keyUrl} target="_blank" rel="noreferrer" className={linkClass}>
                  {t('quickSetup.step2.getKeyLink')}
                  <ExternalLink size={12} />
                </a>
              )}
            </div>
          )}
          {takesUrl && (
            <div className="space-y-2">
              <RegistryField
                label={t('Provider URL')}
                value={value.base_url}
                disabled={disabled}
                onChange={base_url => onChange({ base_url })}
                placeholder={fallbackUrl || 'https://api.example.com/v1'}
              />
              {sponsor && (
                <p className={hintClass}>
                  {t('Get the provider URL:')}{' '}
                  <a
                    href={sponsor.docsUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="text-[var(--primary)] underline underline-offset-4"
                  >
                    {t('Configuration documentation')}
                  </a>
                </p>
              )}
              {fallbackUrl && (
                <p className={hintClass}>
                  {t(
                    'Leave blank to use the provider default. Enter a custom URL for a gateway or private deployment.'
                  )}
                </p>
              )}
            </div>
          )}
        </div>
      )}
      {provider === 'volcengine_speech' && (
        <div className="space-y-2">
          <RegistryField
            label={t('Speech App ID (legacy console only)')}
            value={value.app_id ?? ''}
            disabled={disabled}
            onChange={app_id => onChange({ app_id })}
          />
          <p className={hintClass}>
            {t(
              'Use the Speech console API key. For the legacy console, enter App ID and put the access token in the key field. Ark keys are separate.'
            )}
          </p>
        </div>
      )}
      {!signedIn && (
        <details className={`p-3.5 ${subPanelClass}`}>
          <summary className="cursor-pointer select-none rounded text-[13px] font-medium marker:text-[var(--muted-foreground)]">
            {t('Advanced connection settings')}
          </summary>
          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            {protocols && (
              <label className="block space-y-1.5 text-[13px] font-medium">
                <span className="block">{t('settings.providerServices.protocol')}</span>
                <select
                  className={selectClass}
                  value={apiFormat}
                  disabled={disabled}
                  onChange={e => {
                    const api_format = e.target.value as ApiFormat
                    const next = defaultBaseUrl(option, api_format)
                    onChange({
                      api_format,
                      ...(region && value.base_url && next
                        ? { base_url: regionUrl(region, next) }
                        : {}),
                    })
                  }}
                >
                  {Object.entries(PROTOCOLS)
                    .filter(([key]) => !option?.api_formats || option.api_formats.includes(key))
                    .map(([key, label]) => (
                      <option key={key} value={key}>
                        {t(label)}
                      </option>
                    ))}
                </select>
              </label>
            )}
            {provider !== 'volcengine_speech' && service !== 'search' && (
              <RegistryField
                label={t('API version')}
                value={value.api_version || ''}
                disabled={disabled}
                onChange={api_version => onChange({ api_version })}
              />
            )}
            {service === 'search' && (
              <RegistryField
                label={t('Proxy')}
                value={value.proxy || ''}
                disabled={disabled}
                onChange={proxy => onChange({ proxy })}
              />
            )}
            <div className="sm:col-span-2">
              <RegistryField
                label={t('Extra headers (JSON)')}
                value={stringifyExtraHeaders(value.extra_headers)}
                disabled={disabled}
                onChange={extra_headers => onChange({ extra_headers })}
              />
            </div>
          </div>
          {advanced && <div className="mt-6">{advanced}</div>}
        </details>
      )}
    </div>
  )
}
