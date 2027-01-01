'use client'

import { useTranslation } from 'react-i18next'

import {
  countedServices,
  serviceAmounts,
  shortCount,
  type ServiceUsage,
} from '@/lib/usage-statistics'

/** Labels of the services the backend counts; one not listed here shows its id. */
const SERVICE_NAMES: Readonly<Record<string, string>> = {
  embedding: 'settings.usage.service.embedding',
  web_search: 'settings.usage.service.web_search',
  imagegen: 'settings.usage.service.imagegen',
  videogen: 'settings.usage.service.videogen',
  tts: 'settings.usage.service.tts',
  stt: 'settings.usage.service.stt',
  moderation: 'settings.usage.service.moderation',
  vector_store: 'settings.usage.service.vector_store',
}
const BILLING_NAMES: Readonly<Record<string, string>> = {
  api: 'settings.usage.billing.api',
  subscription: 'settings.usage.billing.subscription',
  local: 'settings.usage.billing.local',
  free: 'settings.usage.billing.free',
}
const UNIT_NAMES: Readonly<Record<string, string>> = {
  tokens: 'settings.usage.unit.tokens',
  characters: 'settings.usage.unit.characters',
  items: 'settings.usage.unit.items',
  images: 'settings.usage.unit.images',
  videos: 'settings.usage.unit.videos',
}

/**
 * The calls that are paid for without being model calls, and the note that
 * says what this page counts. Every figure is DeepTutor's own measurement.
 */
export default function UsageServices({
  services,
  measured,
}: {
  services: readonly ServiceUsage[]
  /** The kinds of call the backend counts, so the note never falls behind it. */
  measured: readonly string[]
}) {
  const { t, i18n } = useTranslation()
  const named = (names: Readonly<Record<string, string>>, id: string) =>
    names[id] ? t(names[id]) : id
  const counted = countedServices(measured, i18n.language, id => named(SERVICE_NAMES, id))

  return (
    <>
      <section aria-label={t('settings.usage.services')}>
        <h2 className="mb-1 text-sm font-medium">{t('settings.usage.services')}</h2>
        <p className="mb-3 text-xs text-[var(--muted-foreground)]">
          {t('settings.usage.servicesHint')}
        </p>
        {services.length ? (
          <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
            <table className="w-full min-w-[640px] text-xs tabular-nums">
              <thead>
                <tr className="border-b border-[var(--border)] bg-[var(--muted)]/40 text-[11px] text-[var(--muted-foreground)]">
                  {[
                    t('settings.usage.service'),
                    t('settings.usage.billing'),
                    t('settings.usage.calls'),
                    t('settings.usage.amount'),
                    t('settings.usage.duration'),
                  ].map((label, index) => (
                    <th
                      key={label}
                      scope="col"
                      className={`px-3 py-3 font-medium ${index > 1 ? 'text-right' : 'text-left'}`}
                    >
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {services.map(row => {
                  const amounts = serviceAmounts(row.units, i18n.language, unit =>
                    named(UNIT_NAMES, unit)
                  )
                  return (
                    <tr
                      key={JSON.stringify([row.service, row.provider, row.model, row.billing])}
                      className="border-b border-[var(--border)]/60 last:border-0 hover:bg-[var(--muted)]/30"
                    >
                      <th
                        scope="row"
                        className="max-w-[220px] break-words px-3 py-3 text-left font-medium"
                      >
                        <span className="block">{named(SERVICE_NAMES, row.service)}</span>
                        {/* Some providers name no model of their own; then the name is not repeated. */}
                        {row.provider && row.model !== row.provider && (
                          <span className="mt-1 block text-[10px] font-normal text-[var(--muted-foreground)]">
                            {[row.provider, row.model].filter(Boolean).join(' · ')}
                          </span>
                        )}
                      </th>
                      <td className="px-3 py-3">
                        {row.billing ? named(BILLING_NAMES, row.billing) : '—'}
                      </td>
                      <td className="px-3 py-3 text-right">
                        {shortCount(row.calls, i18n.language)}
                        {row.failed_calls > 0 && (
                          <span className="ml-1 text-[var(--muted-foreground)]">
                            ({t('settings.usage.failed', { count: row.failed_calls })})
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-3 text-right">{amounts.join(' · ') || '—'}</td>
                      <td className="whitespace-nowrap px-3 py-3 text-right">
                        {t('{{value}} s', { value: row.duration_seconds.toFixed(1) })}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="rounded-xl border border-dashed border-[var(--border)] px-5 py-10 text-center text-sm text-[var(--muted-foreground)]">
            {t('settings.usage.servicesEmpty')}
          </div>
        )}
      </section>
      <p className="text-xs leading-relaxed text-[var(--muted-foreground)]">
        {t('settings.usage.measuredNote', { services: counted })}
      </p>
    </>
  )
}
