'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, Loader2, RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import ProviderIcon from '@/components/common/ProviderIcon'
import { useSettings } from '@/features/settings/store/SettingsStore'
import type { ServiceName } from '@/lib/model-catalog-types'
import { formatConfiguredProviderName } from '@/lib/provider-branding'
import {
  modelChoices,
  savedModelsEdit,
  serviceOption,
  sourceBaseUrl,
  suggestedModels,
} from '@/lib/provider-catalog'
import {
  flattenModels,
  modelProvider,
  modelProviderRef,
  providerIdentity,
  providerProbeInput,
  type ProviderSource,
} from '@/lib/provider-registry'
import { ModelChoice, type ModelSelection } from './ModelChoice'
import { ProbeResult, registryButton, registryPrimary } from './RegistryControls'
import { subPanelClass } from './shared'
import { useProviderProbe } from './useProviderProbe'

/** What each step is for, in the words of someone who has not set one up before. */
export const SETUP_SERVICES: Record<string, { title: string; hint: string }> = {
  llm: { title: 'quickSetup.service.llm', hint: 'quickSetup.service.llmHint' },
  embedding: { title: 'quickSetup.service.embedding', hint: 'quickSetup.service.embeddingHint' },
  search: { title: 'quickSetup.service.search', hint: 'quickSetup.service.searchHint' },
  tts: { title: 'quickSetup.service.tts', hint: 'quickSetup.service.ttsHint' },
  stt: { title: 'quickSetup.service.stt', hint: 'quickSetup.service.sttHint' },
  imagegen: { title: 'quickSetup.service.imagegen', hint: 'quickSetup.service.imagegenHint' },
  videogen: { title: 'quickSetup.service.videogen', hint: 'quickSetup.service.videogenHint' },
}

/** Choose what one service runs on, from the models this account offers. */
export function SetupModelStep({
  service,
  source,
  last,
  onDone,
  onSkip,
  onChangeProvider,
}: {
  service: ServiceName
  source: ProviderSource
  last: boolean
  onDone: () => void
  onSkip: () => void
  onChangeProvider: () => void
}) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const { catalog, providers, connectionTargets, saveRegistry, applying } = useSettings()
  const { pending, probe } = useProviderProbe()
  const bucket = catalog.services[service]
  const rows = flattenModels(catalog, [service])
  const active = rows.find(
    row =>
      row.profile.id === bucket.active_profile_id &&
      (service === 'search' || row.model?.id === bucket.active_model_id)
  )
  const activeSource = active && modelProvider(catalog, service, active.profile, active.model)
  const mine = rows.filter(
    row => providerIdentity(modelProviderRef(service, row.profile, row.model)) === source.id
  )
  const usesThis = activeSource?.id === source.id
  const option = serviceOption(providers, connectionTargets, service, source.provider)
  const discovery = source.source.discovery
  const choices = modelChoices(
    service,
    discovery,
    suggestedModels(service, source.provider, option)
  )
  const [selection, setSelection] = useState<ModelSelection>(() => {
    // Nothing to protect yet, so start from the best match instead of a blank list.
    const first =
      active || mine.length
        ? undefined
        : (choices.find(row => row.recommended && !row.unsorted) ??
          choices.find(row => !row.unsorted))
    return { ids: first ? [first.id] : [], defaultId: first?.id ?? null }
  })
  const managed = 'managed_by' in source.source && Boolean(source.source.managed_by)

  const probeInput = providerProbeInput(source, sourceBaseUrl(source, providers))
  const refresh = useCallback(async () => {
    const result = await probe(probeInput)
    if (result)
      await saveRegistry({ kind: 'provider', ref: source.ref, fields: { discovery: result } })
    // The request is rebuilt from `source` on every render; its identity is the source's.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [probe, saveRegistry, source])
  // Accounts saved before listings were kept have none yet.
  const listed = useRef(false)
  useEffect(() => {
    if (listed.current || discovery || service === 'search' || managed) return
    listed.current = true
    void refresh()
  }, [discovery, managed, refresh, service])

  const save = async () => {
    const existingModel = mine.find(row => row.model?.model === selection.defaultId)
    if (service === 'search' || selection.ids.length) {
      const ok = await saveRegistry(
        savedModelsEdit(
          catalog,
          service,
          source,
          selection.ids,
          selection.defaultId,
          providers,
          connectionTargets
        )
      )
      if (!ok) return
    }
    if (existingModel?.model) {
      const ok = await saveRegistry({
        kind: 'default',
        service,
        profile_id: existingModel.profile.id,
        model_id: existingModel.model.id,
      })
      if (!ok) return
    }
    // Background tasks follow the chat model until someone picks one for them.
    const task = catalog.services.task
    if (
      service === 'llm' &&
      !active &&
      task.mode !== 'inherit' &&
      !task.active_profile_id &&
      !task.selection
    )
      await saveRegistry({ kind: 'task_choice', task: { mode: 'inherit' } })
    onDone()
  }

  const changed =
    service === 'search' ? !usesThis : Boolean(selection.ids.length || selection.defaultId)
  const switchesEmbedding =
    service === 'embedding' && Boolean(active) && Boolean(selection.defaultId)
  const activeName =
    active &&
    (active.model?.name ||
      active.model?.model ||
      active.profile.display_name ||
      active.profile.name)
  return (
    <section
      aria-label={t(SETUP_SERVICES[service].title)}
      className={`min-w-0 space-y-5 p-5 sm:p-6 ${subPanelClass}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-[15px] font-semibold">{t(SETUP_SERVICES[service].title)}</h3>
          <p className="mt-1 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
            {t(SETUP_SERVICES[service].hint)}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2 text-[13px]">
          <ProviderIcon provider={source.provider} size={16} />
          <span className="max-w-[14rem] truncate">
            {formatConfiguredProviderName(source.provider, source.name, uiLanguage)}
          </span>
          <button
            type="button"
            disabled={applying}
            onClick={onChangeProvider}
            className="text-[var(--muted-foreground)] underline decoration-[var(--border)] underline-offset-4 hover:text-[var(--foreground)]"
          >
            {t('quickSetup.model.changeProvider')}
          </button>
        </div>
      </div>
      {active && (
        <p className="text-[13px] text-[var(--muted-foreground)]">
          {t('quickSetup.model.current', {
            model: activeName,
            provider: activeSource
              ? formatConfiguredProviderName(activeSource.provider, activeSource.name, uiLanguage)
              : '',
          })}
        </p>
      )}
      {service === 'search' ? (
        <p className="text-[13px] leading-relaxed">
          {t(usesThis ? 'quickSetup.model.searchInUse' : 'quickSetup.model.searchOffer')}
        </p>
      ) : (
        <>
          {discovery && discovery.status !== 'connected' && !managed && (
            <ProbeResult result={discovery} input={probeInput} />
          )}
          <ModelChoice
            rows={choices}
            existing={mine.flatMap(row => row.model?.model || [])}
            current={usesThis ? active?.model?.model : undefined}
            hasDefault={Boolean(active)}
            value={selection}
            onChange={setSelection}
            disabled={applying}
          />
          {!managed && (
            <button
              type="button"
              disabled={pending || applying}
              onClick={() => void refresh()}
              className="inline-flex items-center gap-1.5 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-50"
            >
              {pending ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
              {t('quickSetup.model.refresh')}
            </button>
          )}
        </>
      )}
      {switchesEmbedding && (
        <p role="status" className="text-[13px] leading-relaxed text-amber-700 dark:text-amber-400">
          {t('quickSetup.model.embeddingSwitch')}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={applying || !changed}
          onClick={() => void save()}
          className={registryPrimary}
        >
          {applying && <Loader2 size={14} className="animate-spin" />}
          {t(last ? 'quickSetup.model.saveAndFinish' : 'quickSetup.model.saveAndContinue')}
          {!applying && !last && <ArrowRight size={14} />}
        </button>
        <button type="button" disabled={applying} onClick={onSkip} className={registryButton}>
          {t(active ? 'quickSetup.model.keep' : 'Skip')}
        </button>
      </div>
    </section>
  )
}
