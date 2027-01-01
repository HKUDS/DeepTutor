'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2, RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import ProviderIcon from '@/components/common/ProviderIcon'
import { useSettings } from '@/features/settings/store/SettingsStore'
import type { Discovery, ServiceName } from '@/lib/model-catalog-types'
import { formatConfiguredProviderName, formatProviderLabel } from '@/lib/provider-branding'
import { ownConnection, reusableSources } from '@/lib/own-connection'
import {
  connectionFields,
  connectionProblem,
  defaultBaseUrl,
  modelChoices,
  newCatalogModel,
  newConnectionValues,
  providerCatalog,
  savedModelsEdit,
  serviceOption,
  sourceBaseUrl,
  suggestedModels,
  type ConnectionValues,
  type ProviderCatalogOption,
} from '@/lib/provider-catalog'
import {
  flattenModels,
  modelProvider,
  providerProbeInput,
  providerServiceSupport,
  SERVICE_TITLES,
  stageRegistryAction,
  updateProvider,
  type ProviderSource,
} from '@/lib/provider-registry'
import { randomUuid } from '@/lib/random-uuid'
import {
  CHATGPT_PLAN_LABEL,
  CHATGPT_PLAN_PROVIDER,
  requestChatGPTPlan,
  type PlanModel,
} from '@/lib/chatgpt-plan'
import { ChatGPTPlanCard } from './ChatGPTPlanCard'
import { ConnectionFields } from './ConnectionFields'
import { ModelChoice, type ModelSelection } from './ModelChoice'
import { ProviderPicker } from './ProviderPicker'
import {
  CONNECTION_PROBLEMS,
  ProbeResult,
  registryButton,
  registryPrimary,
} from './RegistryControls'
import { selectClass, subPanelClass } from './shared'
import { useProviderProbe } from './useProviderProbe'

type Added = { service: ServiceName; profileId: string; modelId?: string }

/**
 * Set up a model from nothing: vendor, key, model.
 *
 * What is entered here belongs to the new entry alone. An account saved in
 * quick setup can be used instead, which is the only thing the two share.
 */
export function AddModelPanel({
  services,
  service,
  sourceId,
  initialModel = '',
  onService,
  onSource,
  onAdded,
  onCancel,
}: {
  services: ServiceName[]
  service: ServiceName
  /** The saved account to use, when the link or the picker named one. */
  sourceId: string | null
  initialModel?: string
  onService: (service: ServiceName) => void
  onSource: (id: string | null) => void
  onAdded: (added: Added) => void
  onCancel?: () => void
}) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const { draft, providers, connectionTargets } = useSettings()
  const [picked, setVendor] = useState<ProviderCatalogOption | null>(null)
  const options = providerCatalog(providers, connectionTargets, uiLanguage, service)
  const vendor =
    sourceId === CHATGPT_PLAN_PROVIDER
      ? options.find(option => option.value === CHATGPT_PLAN_PROVIDER)
      : picked
  const sources = reusableSources(draft)
  const source = sources.find(item => item.id === sourceId)
  const search = service === 'search'
  const title = t(search ? 'Add search configuration' : 'Add model')
  const name = source
    ? formatConfiguredProviderName(source.provider, source.name, uiLanguage)
    : vendor &&
      (vendor.value === 'custom'
        ? t('Custom')
        : formatProviderLabel(vendor.value, vendor.label, uiLanguage))
  return (
    <section aria-label={title} className={`min-w-0 space-y-5 p-5 ${subPanelClass}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-base font-semibold">{title}</h3>
        {onCancel && (
          <button type="button" onClick={onCancel} className={registryButton}>
            {t('Cancel')}
          </button>
        )}
      </div>
      {services.length > 1 && (
        <label className="block max-w-xs space-y-1.5 text-[13px] font-medium">
          <span className="block">{t('Model type')}</span>
          <select
            className={selectClass}
            value={service}
            onChange={event => {
              setVendor(null)
              onService(event.target.value as ServiceName)
            }}
          >
            {services.map(item => (
              <option key={item} value={item}>
                {t(SERVICE_TITLES[item])}
              </option>
            ))}
          </select>
        </label>
      )}
      {name ? (
        <>
          <div className="flex items-center gap-2.5 border-t border-[color-mix(in_srgb,var(--border)_70%,transparent)] pt-5">
            <ProviderIcon provider={source?.provider ?? vendor!.value} size={18} />
            <span className="min-w-0 break-words text-[14px] font-medium">{name}</span>
            <button
              type="button"
              onClick={() => {
                setVendor(null)
                onSource(null)
              }}
              className="shrink-0 text-[13px] text-[var(--muted-foreground)] underline decoration-[var(--border)] underline-offset-4 hover:text-[var(--foreground)]"
            >
              {t('settings.modelConnection.change')}
            </button>
          </div>
          {vendor?.value === CHATGPT_PLAN_PROVIDER && service === 'llm' ? (
            <ChatGPTPlanCard>
              <PlanModels onAdded={onAdded} />
            </ChatGPTPlanCard>
          ) : source ? (
            <SavedAccount
              key={`${source.id}:${service}`}
              service={service}
              source={source}
              initialModel={initialModel}
              onAdded={onAdded}
            />
          ) : (
            <OwnKey
              key={`${vendor!.value}:${service}`}
              service={service}
              option={vendor!}
              onAdded={onAdded}
            />
          )}
        </>
      ) : (
        <ProviderPicker
          key={service}
          options={options}
          onPick={setVendor}
          saved={sources.filter(
            item => providerServiceSupport(item, service, connectionTargets, providers).enabled
          )}
          onSaved={item => onSource(item.id)}
        />
      )}
    </section>
  )
}

function PlanModels({ onAdded }: { onAdded: (added: Added) => void }) {
  const { t } = useTranslation()
  const { draft, mutateCatalog } = useSettings()
  const [models, setModels] = useState<PlanModel[]>()
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [selected, setSelected] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    void requestChatGPTPlan<PlanModel[]>('models', 'GET', signal)
      .then(rows => {
        if (!signal.aborted) setModels(rows)
      })
      .catch(() => {
        if (!signal.aborted) setFailed(true)
      })
    return () => controller.abort()
  }, [attempt])

  const profiles = draft.services.llm.profiles.filter(p => p.binding === CHATGPT_PLAN_PROVIDER)
  const exists = (id: string) => profiles.some(p => p.models.some(m => m.model === id))
  const chosen = models?.find(m => m.id === selected && !exists(m.id))
  const add = () => {
    if (!chosen) return
    const profileId = profiles[0]?.id ?? `llm-profile-${randomUuid()}`
    const modelId = `llm-model-${randomUuid()}`
    mutateCatalog(next => {
      const bucket = next.services.llm
      let profile = bucket.profiles.find(p => p.id === profileId)
      if (!profile) {
        profile = {
          id: profileId,
          name: CHATGPT_PLAN_LABEL,
          binding: CHATGPT_PLAN_PROVIDER,
          base_url: '',
          api_key: '',
          api_version: '',
          models: [],
        }
        bucket.profiles.push(profile)
      }
      profile.models.push({
        id: modelId,
        name: chosen.label,
        model: chosen.id,
        capabilities: { tools: false, vision: false, json_output: false },
      })
      if (!bucket.active_profile_id)
        stageRegistryAction(next, {
          kind: 'default',
          service: 'llm',
          profile_id: profileId,
          model_id: modelId,
        })
    })
    onAdded({ service: 'llm', profileId, modelId })
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select
        className={selectClass}
        aria-label={t('Model ID')}
        disabled={!models?.length}
        value={selected}
        onChange={event => setSelected(event.target.value)}
      >
        <option value="" disabled>
          {t(
            models?.length
              ? 'Choose a model'
              : failed || models
                ? 'No models loaded'
                : 'Loading models'
          )}
        </option>
        {models?.map(model => (
          <option key={model.id} value={model.id} disabled={exists(model.id)}>
            {model.label}
          </option>
        ))}
      </select>
      <button
        type="button"
        className={registryButton}
        disabled={!failed && !models}
        onClick={() => {
          setFailed(false)
          setModels(undefined)
          setSelected('')
          setAttempt(n => n + 1)
        }}
      >
        {t('Refresh')}
      </button>
      <button type="button" className={registryPrimary} disabled={!chosen} onClick={add}>
        {t('Add model')}
      </button>
    </div>
  )
}

function firstChoice(ids: string[], hasDefault: boolean): ModelSelection {
  return { ids, defaultId: hasDefault ? null : (ids[0] ?? null) }
}

/** Vendor, key and models entered on the spot. */
function OwnKey({
  service,
  option,
  onAdded,
}: {
  service: ServiceName
  option: ProviderCatalogOption
  onAdded: (added: Added) => void
}) {
  const { t, i18n } = useTranslation()
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? 'en'
  const { draft, mutateCatalog } = useSettings()
  const search = service === 'search'
  const hasDefault = Boolean(draft.services[service].active_profile_id)
  const [values, setValues] = useState<ConnectionValues>(() =>
    newConnectionValues(option, option.value === 'custom' ? '' : option.label, uiLanguage)
  )
  const [discovery, setDiscovery] = useState<Discovery | null>(null)
  const [manual, setManual] = useState(false)
  const [problem, setProblem] = useState<keyof typeof CONNECTION_PROBLEMS | null>(null)
  const [selection, setSelection] = useState<ModelSelection>({ ids: [], defaultId: null })
  const { pending, probe, cancel } = useProviderProbe()
  const fields = connectionFields(option, values)
  const input = {
    binding: option.value,
    base_url: String(fields.base_url || defaultBaseUrl(option, values.api_format)),
    api_key: fields.api_key as string,
    api_version: values.api_version,
    api_format: values.api_format,
    extra_headers: values.extra_headers,
    proxy: values.proxy ?? '',
    service,
  }
  const suggested = suggestedModels(service, option.value, option)
  const rows = modelChoices(service, discovery ?? undefined, suggested)
  // Codex adds its models itself once the account is signed in.
  if (option.value === 'openai_codex')
    return (
      <ConnectionFields
        provider={option.value}
        service={service}
        option={option}
        value={values}
        onChange={() => {}}
      />
    )

  const ready = () => {
    const missing = connectionProblem(option, values)
    setProblem(missing)
    return !missing
  }
  const check = async () => {
    if (!ready()) return
    const result = await probe(input)
    if (!result) return
    setDiscovery(result)
    const best = modelChoices(service, result, suggested).find(
      row => row.recommended && !row.unsorted
    )
    if (!selection.ids.length && best && result.status !== 'auth_error')
      setSelection(firstChoice([best.id], hasDefault))
  }
  const add = () => {
    if (!ready()) return
    const listed = discovery?.status === 'connected' ? discovery : undefined
    const models = search
      ? []
      : selection.ids.map(id => newCatalogModel(service, id, option, { discovery: listed }))
    const profileId = `${service}-profile-${randomUuid()}`
    const chosen = models.find(model => model.model === selection.defaultId) ?? models[0]
    mutateCatalog(next => {
      const connection = ownConnection(service, option, values, listed)
      const bucket = next.services[service]
      bucket.profiles.push({
        ...connection,
        id: profileId,
        ...(search ? { display_name: connection.name } : {}),
        models,
      })
      if (!bucket.active_profile_id || selection.defaultId)
        stageRegistryAction(next, {
          kind: 'default',
          service,
          profile_id: profileId,
          model_id: chosen?.id,
        })
    })
    onAdded({ service, profileId, modelId: chosen?.id })
  }
  const choosing = !search && (manual || Boolean(discovery))
  return (
    <div className="space-y-5">
      <ConnectionFields
        provider={option.value}
        service={service}
        option={option}
        value={values}
        autoFocus
        onChange={patch => {
          cancel()
          setProblem(null)
          setDiscovery(null)
          setValues(current => ({ ...current, ...patch }))
        }}
      />
      {problem && (
        <p role="alert" className="text-[13px] text-red-600 dark:text-red-400">
          {t(CONNECTION_PROBLEMS[problem])}
        </p>
      )}
      {discovery && <ProbeResult result={discovery} input={input} />}
      {choosing && (
        <ModelChoice
          rows={rows}
          value={selection}
          onChange={setSelection}
          hasDefault={hasDefault}
        />
      )}
      <div className="flex flex-wrap items-center gap-2">
        {(search || choosing) && (
          <button
            type="button"
            disabled={!search && !selection.ids.length}
            onClick={add}
            className={registryPrimary}
          >
            {t(search ? 'Add search configuration' : 'Add selected models')}
          </button>
        )}
        {!search && (
          <button
            type="button"
            disabled={pending}
            onClick={() => void check()}
            className={choosing ? registryButton : registryPrimary}
          >
            {pending && <Loader2 size={14} className="animate-spin" />}
            {t(pending ? 'quickSetup.connect.checking' : 'settings.modelConnection.detect')}
          </button>
        )}
        {!search && !choosing && (
          <button type="button" onClick={() => setManual(true)} className={registryButton}>
            {t('settings.modelConnection.manual')}
          </button>
        )}
      </div>
    </div>
  )
}

/** Models from an account that is already connected. */
function SavedAccount({
  service,
  source,
  initialModel,
  onAdded,
}: {
  service: ServiceName
  source: ProviderSource
  initialModel: string
  onAdded: (added: Added) => void
}) {
  const { t } = useTranslation()
  const { draft, providers, connectionTargets, mutateCatalog } = useSettings()
  const { pending, probe } = useProviderProbe()
  const hasDefault = Boolean(draft.services[service].active_profile_id)
  const [selection, setSelection] = useState<ModelSelection>(() =>
    firstChoice(initialModel ? [initialModel] : [], hasDefault)
  )
  const search = service === 'search'
  const discovery = source.source.discovery
  const option = serviceOption(providers, connectionTargets, service, source.provider)
  const input = providerProbeInput(source, sourceBaseUrl(source, providers))
  const refresh = useCallback(async () => {
    const result = await probe(input)
    if (result) mutateCatalog(next => updateProvider(next, source.ref, 'discovery', result))
    // The request is rebuilt from `source` on every render; its identity is the source's.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [probe, mutateCatalog, source])
  const listed = useRef(false)
  useEffect(() => {
    if (listed.current || discovery || search) return
    listed.current = true
    void refresh()
  }, [discovery, refresh, search])
  const existing = flattenModels(draft, [service]).filter(
    row => modelProvider(draft, row.service, row.profile, row.model)?.id === source.id
  )
  const add = () => {
    const edit = savedModelsEdit(
      draft,
      service,
      source,
      selection.ids,
      selection.defaultId,
      providers,
      connectionTargets
    )
    // Adding a search setup never takes over from the one in use.
    if (search && hasDefault) delete edit.default_id
    mutateCatalog(next => {
      stageRegistryAction(next, edit)
      const added = existing.find(row => row.model?.model === selection.defaultId)
      if (added)
        stageRegistryAction(next, {
          kind: 'default',
          service,
          profile_id: added.profile.id,
          model_id: added.model?.id,
        })
    })
    onAdded({
      service,
      profileId: edit.profile_id!,
      modelId: edit.default_id ?? edit.models?.[0]?.id,
    })
  }
  const active = draft.services[service]
  return (
    <div className="space-y-5">
      {!search && (
        <>
          {discovery && discovery.status !== 'connected' && (
            <ProbeResult result={discovery} input={input} />
          )}
          <ModelChoice
            rows={modelChoices(
              service,
              discovery,
              suggestedModels(service, source.provider, option)
            )}
            existing={existing.flatMap(row => row.model?.model || [])}
            current={
              existing.find(
                row =>
                  row.profile.id === active.active_profile_id &&
                  row.model?.id === active.active_model_id
              )?.model?.model
            }
            value={selection}
            onChange={setSelection}
            hasDefault={hasDefault}
          />
        </>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={!search && !selection.ids.length}
          onClick={add}
          className={registryPrimary}
        >
          {t(search ? 'Add search configuration' : 'Add selected models')}
        </button>
        {!search && (
          <button
            type="button"
            disabled={pending}
            onClick={() => void refresh()}
            className={registryButton}
          >
            {pending ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
            {t('quickSetup.model.refresh')}
          </button>
        )}
      </div>
    </div>
  )
}
