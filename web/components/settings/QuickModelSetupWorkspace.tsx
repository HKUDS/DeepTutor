'use client'

import Link from 'next/link'
import { useEffect, useRef, useState } from 'react'
import { ArrowRight, Check, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useSettings } from '@/features/settings/store/SettingsStore'
import { scrollToSettingsElement } from '@/features/settings/navigation/settings-scroll'
import type { ServiceName } from '@/lib/model-catalog-types'
import { formatConfiguredProviderName } from '@/lib/provider-branding'
import { CHATGPT_PLAN_PROVIDER } from '@/lib/chatgpt-plan'
import { providerCatalog, sourceOption } from '@/lib/provider-catalog'
import {
  providerRegistry,
  providerServiceSupport,
  type ProviderSource,
} from '@/lib/provider-registry'
import { ProviderPicker } from './ProviderPicker'
import { registryButton, registryPrimary } from './RegistryControls'
import { SetupConnectStep } from './SetupConnectStep'
import { SetupHome } from './SetupHome'
import { SETUP_SERVICES, SetupModelStep } from './SetupModelStep'
import { subPanelClass } from './shared'

/** Chat first: it is the only one DeepTutor cannot work without. */
const STEP_ORDER: ServiceName[] = [
  'llm',
  'embedding',
  'search',
  'tts',
  'stt',
  'imagegen',
  'videogen',
]

/** `only` is the one service a provider is being chosen for. */
type Stage =
  | { view: 'home'; finished?: boolean }
  | { view: 'pick'; only?: ServiceName }
  | { view: 'connect'; vendor: string; only?: ServiceName; key?: string }
  | { view: 'edit'; sourceId: string }
  | { view: 'models'; sourceId: string; service?: ServiceName }

/**
 * One place to connect accounts and choose what each service runs on.
 *
 * Every step saves as it is finished, so leaving halfway keeps what was done
 * and each model page shows it right away. The stage lives in the URL, which is
 * also how the former provider page's links land here.
 */
export function QuickModelSetupWorkspace() {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const { catalog, providers, connectionTargets, catalogEditable, settingsLoading } = useSettings()
  const [stage, setStage] = useState<Stage>({ view: 'home' })
  // The account being walked through every service; null while setting up just one.
  const [mainId, setMainId] = useState<string | null>(null)
  const top = useRef<HTMLDivElement>(null)
  const restored = useRef(false)
  const sources = providerRegistry(catalog).filter(item => item.provider !== CHATGPT_PLAN_PROVIDER)
  const findSource = (id: string) => sources.find(source => source.id === id)
  const vendors = providerCatalog(providers, connectionTargets, uiLanguage)
  const main = mainId ? findSource(mainId) : undefined
  const serves = (source: ProviderSource | undefined, service: ServiceName) =>
    Boolean(source && providerServiceSupport(source, service, connectionTargets, providers).enabled)

  const go = (next: Stage) => {
    setStage(next)
    const query = new URLSearchParams()
    if (next.view === 'pick' || next.view === 'connect') query.set('add', '1')
    if (next.view === 'connect') query.set('vendor', next.vendor)
    if ((next.view === 'pick' || next.view === 'connect') && next.only)
      query.set('service', next.only)
    if (next.view === 'edit' || next.view === 'models') query.set('provider', next.sourceId)
    if (next.view === 'models') query.set('step', next.service ?? 'first')
    window.history.replaceState(
      null,
      '',
      `${window.location.pathname}${query.size ? `?${query}` : ''}`
    )
    requestAnimationFrame(() => scrollToSettingsElement(top.current))
  }

  /** Choose models from an account: for one service, or for all of them in turn. */
  const openModels = (sourceId: string, service?: ServiceName, everything = !service) => {
    if (everything) setMainId(sourceId)
    go({ view: 'models', sourceId, service })
  }
  /** A step of the walk-through; another vendor steps in where this one has nothing. */
  const openStep = (service: ServiceName) =>
    go(
      main && serves(main, service)
        ? { view: 'models', sourceId: main.id, service }
        : { view: 'pick', only: service }
    )

  useEffect(() => {
    if (restored.current || settingsLoading || !catalogEditable) return
    restored.current = true
    const query = new URLSearchParams(window.location.search)
    const asService = (value: string | null) => STEP_ORDER.find(service => service === value)
    const source = findSource(query.get('provider') ?? '')
    const vendor = query.get('vendor')
    const only = asService(query.get('service'))
    if (source) {
      const step = query.get('step')
      if (step) openModels(source.id, asService(step), true)
      else setStage({ view: 'edit', sourceId: source.id })
    } else if (vendor && vendors.some(option => option.value === vendor))
      setStage({ view: 'connect', vendor, only })
    else if (query.get('add') === '1') setStage({ view: 'pick', only })
    // Read once, when the catalog has arrived; afterwards the page drives the URL.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settingsLoading, catalogEditable])

  if (catalogEditable === false)
    return (
      <div className={`space-y-3 p-5 ${subPanelClass}`}>
        <p className="text-[13.5px] leading-relaxed text-[var(--muted-foreground)]">
          {t('Only administrators can manage providers.')}
        </p>
        <Link href="/chat" className={registryPrimary}>
          {t('quickSetup.action.startChat')}
          <ArrowRight size={14} />
        </Link>
      </div>
    )
  if (settingsLoading) return <div className="min-h-48" aria-busy="true" />

  const following = (service: ServiceName) =>
    mainId
      ? STEP_ORDER.slice(STEP_ORDER.indexOf(service) + 1).find(
          item => serves(main, item) || !catalog.services[item].active_profile_id
        )
      : undefined
  const next = (service: ServiceName) => {
    const step = following(service)
    if (step) return openStep(step)
    setMainId(null)
    go({ view: 'home', finished: true })
  }
  const leave = () => {
    setMainId(null)
    go({ view: 'home' })
  }

  // Nothing is set up yet, so there is no overview to show first.
  const view: Stage = stage.view === 'home' && !sources.length ? { view: 'pick' } : stage
  const editing = view.view === 'edit' ? findSource(view.sourceId) : undefined
  const choosing = view.view === 'models' ? findSource(view.sourceId) : undefined
  const service =
    view.view === 'models'
      ? (view.service ?? STEP_ORDER.find(item => serves(choosing, item)))
      : undefined

  if (
    view.view === 'home' ||
    (view.view === 'edit' && !editing) ||
    (view.view === 'models' && !(choosing && service))
  )
    return (
      <div ref={top} className="scroll-mt-4">
        <SetupHome
          services={STEP_ORDER}
          sources={sources}
          finished={view.view === 'home' && Boolean(view.finished)}
          onAdd={() => go({ view: 'pick' })}
          onService={service => go({ view: 'pick', only: service })}
          onModels={source => openModels(source.id)}
          onEdit={source => go({ view: 'edit', sourceId: source.id })}
        />
      </div>
    )

  const only = view.view === 'pick' || view.view === 'connect' ? view.only : undefined
  const pickList = only ? vendors.filter(option => option.services.includes(only)) : vendors
  // Accounts that can already serve this step need no new key at all.
  const reusable = only ? sources.filter(source => serves(source, only)) : []
  const step = service ?? only
  // Mid-walk, choosing another vendor for one service is still the third stage.
  const position = main || view.view === 'models' ? 2 : view.view === 'pick' ? 0 : 1

  return (
    <div ref={top} className="scroll-mt-4 space-y-5">
      {view.view !== 'edit' && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <ol className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
            {[
              'quickSetup.stage.provider',
              'quickSetup.stage.connect',
              'quickSetup.stage.models',
            ].map((label, index) => (
              <li
                key={label}
                aria-current={index === position ? 'step' : undefined}
                className={`flex items-center gap-2 ${index === position ? 'font-medium' : 'text-[var(--muted-foreground)]'}`}
              >
                {index > 0 && <span aria-hidden className="h-px w-5 bg-[var(--border)]" />}
                <span
                  className={`flex size-5 items-center justify-center rounded-full text-[11px] font-medium ${
                    index <= position
                      ? 'bg-[var(--foreground)] text-[var(--background)]'
                      : 'border border-[var(--border)]'
                  }`}
                >
                  {index < position ? <Check size={12} strokeWidth={2.4} /> : index + 1}
                </span>
                {t(label)}
              </li>
            ))}
          </ol>
          {sources.length > 0 && (
            <button
              type="button"
              onClick={leave}
              className="inline-flex items-center gap-1 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            >
              <X size={14} />
              {t('quickSetup.action.finishLater')}
            </button>
          )}
        </div>
      )}

      {main && step && view.view !== 'connect' && (
        <nav aria-label={t('quickSetup.stage.models')} className="flex flex-wrap gap-1.5">
          {STEP_ORDER.map(item => (
            <button
              key={item}
              type="button"
              aria-current={item === step ? 'step' : undefined}
              onClick={() => openStep(item)}
              className={`inline-flex min-h-8 items-center gap-1 rounded-full border px-3 text-[12.5px] transition-colors ${
                item === step
                  ? 'border-[var(--foreground)] font-medium'
                  : 'border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
              }`}
            >
              {catalog.services[item].active_profile_id && <Check size={12} strokeWidth={2.4} />}
              {t(SETUP_SERVICES[item].title)}
            </button>
          ))}
        </nav>
      )}

      {view.view === 'pick' && (
        <section className="space-y-4">
          <div>
            <h2 className="text-[15px] font-semibold">
              {only
                ? t('quickSetup.pick.titleFor', { service: t(SETUP_SERVICES[only].title) })
                : t('quickSetup.pick.title')}
            </h2>
            <p className="mt-1 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
              {only && main && !serves(main, only)
                ? t('quickSetup.pick.notOffered', {
                    provider: formatConfiguredProviderName(main.provider, main.name, uiLanguage),
                  })
                : t(only ? SETUP_SERVICES[only].hint : 'quickSetup.pick.hint')}
            </p>
          </div>
          <ProviderPicker
            key={only ?? 'all'}
            options={pickList}
            saved={reusable}
            onSaved={source => openModels(source.id, only)}
            filterable={!only}
            configured={new Set(sources.map(source => source.provider))}
            onPick={option => go({ view: 'connect', vendor: option.value, only })}
          />
          {main && only && (
            <div className="flex gap-2">
              {serves(main, only) && (
                <button type="button" className={registryButton} onClick={() => openStep(only)}>
                  {t('Back')}
                </button>
              )}
              <button type="button" className={registryButton} onClick={() => next(only)}>
                {t('Skip')}
              </button>
            </div>
          )}
        </section>
      )}

      {view.view === 'connect' &&
        (() => {
          const option = vendors.find(item => item.value === view.vendor)
          return option ? (
            <SetupConnectStep
              key={option.value}
              option={option}
              initialKey={view.key}
              saved={sources.filter(source => source.provider === option.value)}
              onVendor={(vendor, key) => go({ view: 'connect', vendor, key, only: view.only })}
              onUse={source => openModels(source.id, view.only)}
              onConnected={id => openModels(id, view.only)}
              onBack={() => go({ view: 'pick', only: view.only })}
            />
          ) : null
        })()}

      {editing && (
        <SetupConnectStep
          key={editing.id}
          option={sourceOption(editing, providers)}
          source={editing}
          saved={[]}
          onVendor={() => {}}
          onUse={() => {}}
          onConnected={leave}
          onBack={leave}
        />
      )}

      {choosing && service && (
        <SetupModelStep
          // Starts over once an account's first listing arrives.
          key={`${choosing.id}:${service}:${Boolean(choosing.source.discovery)}`}
          service={service}
          source={choosing}
          last={!following(service)}
          onDone={() => next(service)}
          onSkip={() => next(service)}
          onChangeProvider={() => go({ view: 'pick', only: service })}
        />
      )}
    </div>
  )
}
