'use client'

import Link from 'next/link'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowRight, RefreshCw } from 'lucide-react'
import { agentGlyph } from '@/components/agents/agent-icons'
import ProviderIcon from '@/components/common/ProviderIcon'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { SETTINGS_CATEGORIES } from '@/features/settings/navigation/settings-nav'
import { useSettings } from '@/features/settings/store/SettingsStore'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import { isLoopbackHostname } from '@/lib/codex-oauth'
import {
  CLI_PROVIDER_LINKS,
  discoverLocalAgents,
  isLocalAgentBinding,
  localChatModels,
  localModelUpdate,
  localProfile,
  type LocalAgent,
} from '@/lib/local-agents'
import { flattenModels, modelRemovalBlock, type RegistryModelRow } from '@/lib/provider-registry'
import { registryButton, registryDanger, registryPrimary } from './RegistryControls'
import { selectClass, subPanelClass } from './shared'

const statusMessages = {
  installed: 'Installed · Login not verified',
  signed_in: 'Signed in',
  configured: 'Configured',
  login_required: 'Sign in from your terminal, then refresh.',
  ready: 'Ready to use',
  unsupported: 'Not supported',
  unavailable: 'Unavailable',
  workspace_unavailable: 'Could not refresh — retry',
  custom: 'Custom configuration · Check the account in your CLI.',
  quota_exhausted: 'Your model credit or quota ran out.',
} satisfies Record<LocalAgent['status'], string>

const agentPages = SETTINGS_CATEGORIES.find(item => item.key === 'agents')?.children

function setupLink(id: string) {
  if (CLI_PROVIDER_LINKS.has(id)) return `/settings/connections?add=1&vendor=${id}`
  const page = agentPages?.find(item => item.key === `agent-${id.replaceAll('_', '-')}`)
  return page ? `/settings/${page.key}` : null
}

export function LocalAgentConnections({
  disabled,
  onConnected,
}: {
  disabled?: boolean
  onConnected?: () => void
}) {
  const { t } = useTranslation()
  const { catalog, catalogEditable, draftState, applying, saveProvider, saveRegistry } =
    useSettings()
  const auth = useAuthStatus()
  const allowed =
    catalogEditable === true &&
    auth.statusAvailable &&
    auth.authenticated &&
    !auth.enabled &&
    typeof window !== 'undefined' &&
    isLoopbackHostname(window.location.hostname)
  const [agents, setAgents] = useState<LocalAgent[] | null>(null)
  const [scanning, setScanning] = useState(true)
  const [failed, setFailed] = useState(false)
  const [revision, setRevision] = useState(0)
  const [choices, setChoices] = useState<Record<string, string>>({})
  const [removing, setRemoving] = useState<RegistryModelRow | null>(null)

  useEffect(() => {
    if (!allowed) return
    const controller = new AbortController()
    const { signal } = controller
    discoverLocalAgents(signal)
      .then(result => {
        if (!signal.aborted) setAgents(result)
      })
      .catch(() => {
        if (!signal.aborted) {
          setFailed(true)
          setAgents(null)
        }
      })
      .finally(() => {
        if (!signal.aborted) setScanning(false)
      })
    return () => controller.abort()
  }, [allowed, revision])

  if (!allowed || (!agents && !scanning && !failed)) return null
  const { llm } = catalog.services
  const saved = flattenModels(catalog, ['llm']).filter(
    row =>
      isLocalAgentBinding(row.profile.binding) &&
      !row.model?.provider_ref &&
      !row.profile.provider_ref
  )
  const active = (row: RegistryModelRow) =>
    row.profile.id === llm.active_profile_id && row.model?.id === llm.active_model_id
  const locked = disabled || scanning || applying || draftState !== 'clean'
  const disconnect = (row: RegistryModelRow) => {
    const blocked = modelRemovalBlock(catalog, row.service, row.profile.id, row.model?.id)
    if (blocked) {
      return (
        <p className="text-xs text-[var(--muted-foreground)]">
          {blocked === 'task'
            ? t('Choose another background task model before removing this model.')
            : t('Remove this model from the fallback chain first.')}
        </p>
      )
    }
    return (
      <button
        type="button"
        className={registryDanger}
        disabled={locked}
        onClick={() => setRemoving(row)}
      >
        {t('Disconnect')}
      </button>
    )
  }

  return (
    <section
      aria-label={t('Use existing AI services on this computer')}
      className={`mb-5 ${subPanelClass}`}
    >
      <header className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 sm:px-5">
        <h2 className="text-sm font-semibold">{t('Use existing AI services on this computer')}</h2>
        <button
          type="button"
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[13px] text-[var(--muted-foreground)] hover:bg-[var(--accent)] hover:text-[var(--foreground)] disabled:opacity-60"
          disabled={scanning || applying}
          onClick={() => {
            setScanning(true)
            setFailed(false)
            setChoices({})
            setRevision(value => value + 1)
          }}
        >
          <RefreshCw size={13} aria-hidden className={scanning ? 'animate-spin' : ''} />
          {t(scanning ? 'Checking...' : 'Refresh')}
        </button>
      </header>
      {failed && (
        <p role="alert" className="px-5 pb-4 text-[13px]">
          {t('Could not refresh — retry')}
        </p>
      )}
      {agents && (
        <>
          <p role="status" className="px-4 pb-3 text-[13px] text-[var(--muted-foreground)] sm:px-5">
            {!agents.length
              ? t('No local services found. Install a supported CLI or add a provider.')
              : draftState !== 'clean'
                ? t('Apply or discard pending changes before connecting.')
                : t(
                    'Connecting sets the default chat model. Your CLI manages sign-in and usage limits.'
                  )}
          </p>
          {agents.map(agent => {
            const Glyph = agentGlyph(agent.id)
            const models = localChatModels(agent)
            const selected =
              models.find(model => model.id === choices[agent.id]) ??
              models.find(model =>
                saved.some(row => active(row) && row.model?.model === model.id)
              ) ??
              models[0]
            const existing = saved.find(
              row => row.profile.binding === agent.binding && row.model?.model === selected?.id
            )
            const update = existing?.model && selected && localModelUpdate(existing.model, selected)
            const link = setupLink(agent.id)
            const connect = async () => {
              if (!selected || locked) return
              const success = existing
                ? await saveRegistry({
                    kind: 'default',
                    service: 'llm',
                    profile_id: existing.profile.id,
                    model_id: existing.model!.id,
                  })
                : await saveProvider('llm', localProfile(agent, selected))
              if (success) onConnected?.()
            }
            return (
              <div
                key={agent.id}
                className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border)] px-4 py-3 sm:px-5"
              >
                <div className="flex min-w-0 items-center gap-3">
                  {Glyph ? (
                    <Glyph size={22} className="shrink-0" />
                  ) : (
                    <ProviderIcon provider={agent.id} size={22} />
                  )}
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="text-sm font-medium">{agent.name}</span>
                      {agent.version && (
                        <span className="text-xs text-[var(--muted-foreground)]">
                          {agent.version}
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 break-words text-[13px] text-[var(--muted-foreground)]">
                      <span className={selected ? 'text-emerald-700 dark:text-emerald-400' : ''}>
                        {t(statusMessages[agent.status] ?? 'Unavailable')}
                      </span>
                      {agent.plan &&
                        ` · ${agent.id === 'codex' ? 'ChatGPT ' : ''}${agent.plan.charAt(0).toUpperCase()}${agent.plan.slice(1)}`}
                      {agent.account && ` · ${agent.account}`}
                      {agent.status === 'login_required' && agent.login_command && (
                        <code className="ml-1 inline-block select-all rounded bg-[var(--muted)] px-1.5 py-0.5">
                          {agent.login_command}
                        </code>
                      )}
                    </div>
                  </div>
                </div>
                {selected ? (
                  <div className="flex min-w-0 flex-wrap items-center gap-2 sm:justify-end">
                    <select
                      className={`${selectClass} !w-auto max-w-[165px] !pr-9`}
                      aria-label={`${agent.name} · ${t('Model')}`}
                      value={selected.id}
                      disabled={locked}
                      onChange={event =>
                        setChoices({ ...choices, [agent.id]: event.currentTarget.value })
                      }
                    >
                      {models.map(model => (
                        <option key={model.id} value={model.id}>
                          {model.name}
                        </option>
                      ))}
                    </select>
                    {existing && active(existing) ? (
                      <Link href="/chat" className={registryPrimary}>
                        {t('quickSetup.action.startChat')} <ArrowRight size={14} />
                      </Link>
                    ) : (
                      <button
                        type="button"
                        className={registryPrimary}
                        disabled={locked}
                        onClick={() => void connect()}
                      >
                        {t(llm.active_model_id ? 'Set as default' : 'Use existing login')}
                      </button>
                    )}
                    {existing && update && (
                      <button
                        type="button"
                        className={registryButton}
                        disabled={locked}
                        onClick={() => void saveRegistry({
                          kind: 'model',
                          service: 'llm',
                          profile_id: existing.profile.id,
                          model_id: update.id,
                          model: update,
                        })}
                      >
                        {t('Update model capabilities')}
                      </button>
                    )}
                    {existing && disconnect(existing)}
                  </div>
                ) : link ? (
                  <Link href={link} className={registryButton}>
                    {t('Configure')} <ArrowRight size={14} />
                  </Link>
                ) : (
                  <span className="text-xs text-[var(--muted-foreground)]">
                    {t('Not supported')}
                  </span>
                )}
              </div>
            )
          })}
          {saved
            .filter(
              row =>
                !agents.some(agent =>
                  localChatModels(agent).some(model => model.id === row.model?.model)
                )
            )
            .map(row => (
              <div
                className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] px-5 py-3 text-[13px]"
                key={row.key}
              >
                <span>
                  {row.profile.name} · {row.model?.name} · {t('Unavailable')}
                </span>
                {disconnect(row)}
              </div>
            ))}
        </>
      )}
      {removing && (
        <ConfirmDialog
          open
          title={t('Disconnect')}
          tone="danger"
          confirmLabel={t('Disconnect')}
          busy={applying}
          onCancel={() => setRemoving(null)}
          onConfirm={async () => {
            if (locked) return
            await saveRegistry({
              kind: 'model',
              service: 'llm',
              profile_id: removing.profile.id,
              model_id: removing.model!.id,
              delete: true,
            })
            setRemoving(null)
          }}
        >
          {t(
            'Disconnect “{{name}}”? This only removes the connection; your local agent is untouched.',
            { name: removing.model?.name }
          )}
        </ConfirmDialog>
      )}
    </section>
  )
}
