'use client'

import { useState, type FormEvent } from 'react'
import { ArrowRight, Loader2 } from 'lucide-react'
import { ChatGPTPlanCard } from './ChatGPTPlanCard'
import { CHATGPT_PLAN_PROVIDER } from '@/lib/chatgpt-plan'
import { useTranslation } from 'react-i18next'
import ProviderIcon from '@/components/common/ProviderIcon'
import { useSettings } from '@/features/settings/store/SettingsStore'
import type { Discovery } from '@/lib/model-catalog-types'
import { formatConfiguredProviderName, formatProviderLabel } from '@/lib/provider-branding'
import {
  connectionFields,
  connectionProblem,
  defaultBaseUrl,
  newConnectionValues,
  sourceValues,
  type ConnectionValues,
  type ProviderCatalogOption,
} from '@/lib/provider-catalog'
import type { ProviderProbeInput } from '@/lib/provider-probe'
import type { ProviderSource } from '@/lib/provider-registry'
import { findQuickPreset, vendorForKey } from '@/lib/quick-setup-presets'
import { randomUuid } from '@/lib/random-uuid'
import { ConnectionFields } from './ConnectionFields'
import { ProviderServices } from './ProviderServices'
import {
  CONNECTION_PROBLEMS,
  ProbeResult,
  registryButton,
  registryPrimary,
} from './RegistryControls'
import { subPanelClass } from './shared'
import { useProviderProbe } from './useProviderProbe'

/**
 * One account: enter the key, check it, save it.
 *
 * Checked before saving, so a wrong key is caught while it is still on screen.
 * A vendor that cannot list models still connects, and any other failure can be
 * saved on purpose: the address may only be reachable later.
 */
export function SetupConnectStep({
  option,
  source,
  saved,
  initialKey = '',
  onVendor,
  onUse,
  onConnected,
  onBack,
}: {
  option: ProviderCatalogOption
  /** The account being edited; absent for a new one. */
  source?: ProviderSource
  /** Accounts already saved for this vendor. */
  saved: ProviderSource[]
  initialKey?: string
  /** A pasted key that can only belong to another vendor. */
  onVendor: (provider: string, key: string) => void
  onUse: (source: ProviderSource) => void
  onConnected: (sourceId: string) => void
  onBack: () => void
}) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const { saveRegistry, applying } = useSettings()
  const label =
    option.value === 'custom'
      ? t('Custom')
      : formatProviderLabel(option.value, option.label, uiLanguage)
  const [values, setValues] = useState<ConnectionValues>(() =>
    source
      ? sourceValues(source, option)
      : {
          ...newConnectionValues(option, option.value === 'custom' ? '' : option.label, uiLanguage),
          api_key: initialKey,
        }
  )
  const [problem, setProblem] = useState<keyof typeof CONNECTION_PROBLEMS | null>(null)
  const [failure, setFailure] = useState<Discovery | null>(null)
  const [accountId] = useState(() => source?.ref.connection_id ?? `conn-${randomUuid()}`)
  const { pending, probe, cancel } = useProviderProbe()
  const saving = applying
  const tagline = findQuickPreset(option.value)?.taglineKey
  const fields = connectionFields(option, values)
  const input: ProviderProbeInput = {
    ...(source?.ref ?? {}),
    binding: option.value,
    base_url: String(fields.base_url || defaultBaseUrl(option, values.api_format)),
    api_key: fields.api_key as string,
    api_version: values.api_version,
    api_format: values.api_format,
    extra_headers: values.extra_headers,
    proxy: values.proxy ?? '',
    service: source?.service ?? option.service,
  }

  const change = (patch: Partial<ConnectionValues>) => {
    const vendor = typeof patch.api_key === 'string' ? vendorForKey(patch.api_key) : null
    // A relay the user names themselves may legitimately take any key.
    if (vendor && !source && vendor !== option.value && !option.value.startsWith('custom')) {
      onVendor(vendor, patch.api_key as string)
      return
    }
    cancel()
    setProblem(null)
    setFailure(null)
    setValues(current => ({ ...current, ...patch }))
  }

  // A failure is kept too: it explains the empty list and is not tried again unasked.
  const save = async (discovery: Discovery) => {
    const ok = await saveRegistry({
      kind: 'provider',
      ref: source?.ref ?? { connection_id: accountId },
      fields: {
        ...fields,
        ...(source ? {} : { provider: option.value, source_service: option.service }),
        discovery,
      },
    })
    if (ok) onConnected(source?.id ?? `connection:${accountId}`)
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (pending || saving) return
    const missing = connectionProblem(option, values)
    setProblem(missing)
    if (missing) return
    setFailure(null)
    const result = await probe(input)
    if (!result) return
    if (result.status === 'connected' || result.status === 'unavailable') await save(result)
    else setFailure(result)
  }

  if (option.value === CHATGPT_PLAN_PROVIDER)
    return (
      <div className="space-y-4">
        <ChatGPTPlanCard />
        <button type="button" className={registryButton} onClick={onBack}>
          {t('Back')}
        </button>
      </div>
    )

  // Codex signs in through its own account entry, which appears once it is done.
  const managed = option.value === 'openai_codex'
  const others = source ? [] : saved

  return (
    <form onSubmit={submit} noValidate className={`min-w-0 space-y-5 p-5 sm:p-6 ${subPanelClass}`}>
      <div>
        <div className="flex items-center gap-2.5">
          <ProviderIcon provider={option.value} size={20} />
          <h3 className="min-w-0 break-words text-[15px] font-semibold">
            {source
              ? formatConfiguredProviderName(source.provider, source.name, uiLanguage)
              : label}
          </h3>
        </div>
        {!source && tagline && (
          <p className="mt-1.5 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
            {t(tagline)}
          </p>
        )}
      </div>
      {others.length > 0 && (
        <div className="space-y-2">
          <p className="text-[13px] font-medium">{t('quickSetup.connect.useSaved')}</p>
          <div className="flex flex-wrap gap-2">
            {others.map(item => (
              <button
                key={item.id}
                type="button"
                disabled={saving}
                onClick={() => onUse(item)}
                className={registryButton}
              >
                {formatConfiguredProviderName(item.provider, item.name, uiLanguage)}
                <ArrowRight size={13} />
              </button>
            ))}
          </div>
          {!managed && (
            <p className="text-[13px] text-[var(--muted-foreground)]">
              {t('quickSetup.connect.orNew')}
            </p>
          )}
        </div>
      )}
      <ConnectionFields
        provider={option.value}
        service={source?.service ?? option.service}
        option={option}
        value={values}
        onChange={change}
        disabled={saving}
        autoFocus={!source}
        advanced={
          source && !source.service ? (
            <ProviderServices
              source={{
                ...source,
                source: { ...source.source, service_overrides: values.service_overrides },
              }}
              onChange={service_overrides => change({ service_overrides })}
            />
          ) : undefined
        }
      />
      {problem && (
        <p role="alert" className="text-[13px] text-red-600 dark:text-red-400">
          {t(CONNECTION_PROBLEMS[problem])}
        </p>
      )}
      {failure && (
        <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/[0.06] p-3.5">
          <ProbeResult result={failure} input={input} />
          <button
            type="button"
            disabled={saving}
            onClick={() => void save(failure)}
            className="mt-2 text-[13px] underline underline-offset-4 disabled:opacity-50"
          >
            {t('quickSetup.connect.saveAnyway')}
          </button>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {!managed && (
          <button type="submit" disabled={pending || saving} className={registryPrimary}>
            {(pending || saving) && <Loader2 size={14} className="animate-spin" />}
            {t(
              pending
                ? 'quickSetup.connect.checking'
                : saving
                  ? 'Saving…'
                  : source
                    ? 'quickSetup.connect.checkAndSave'
                    : 'quickSetup.connect.checkAndContinue'
            )}
          </button>
        )}
        <button type="button" disabled={saving} onClick={onBack} className={registryButton}>
          {t('Back')}
        </button>
      </div>
    </form>
  )
}
