'use client'

import { useCallback, useEffect, useState, type SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'

import { useSettingsAccess } from '@/features/settings/navigation/SettingsAccessProvider'
import { useStagedSettings } from '@/features/settings/store/useStagedSettings'
import { apiFetch, apiUrl } from '@/lib/api'
import { EXTENSION_ENDPOINTS } from '@/lib/settings-extensions'
import ChatResponseTimeoutRow from './ChatResponseTimeoutRow'
import { NumberRow } from './NumberRow'
import { SettingSection } from './shared'

/** Mirrors `HARNESS_LIMIT_RANGES` in the backend, which owns the bounds. */
type Limit =
  | 'llm_chat_max_retries'
  | 'llm_task_max_retries'
  | 'llm_stream_idle_timeout_seconds'
  | 'llm_connect_timeout_seconds'
  | 'llm_write_timeout_seconds'
  | 'llm_pool_timeout_seconds'
  | 'web_search_max_results'
  | 'imagegen_timeout_seconds'
  | 'videogen_timeout_seconds'

type LimitRow = { name: Limit; label: string; help: string }

const RELIABILITY: LimitRow[] = [
  {
    name: 'llm_chat_max_retries',
    label: 'settings.harness.chatRetries',
    help: 'settings.harness.chatRetriesHint',
  },
  {
    name: 'llm_task_max_retries',
    label: 'settings.harness.taskRetries',
    help: 'settings.harness.taskRetriesHint',
  },
  {
    name: 'llm_stream_idle_timeout_seconds',
    label: 'settings.harness.silence',
    help: 'settings.harness.silenceHint',
  },
]

/** The three waits of one HTTP request, for the provider that makes its own. */
const CONNECTION: LimitRow[] = [
  {
    name: 'llm_connect_timeout_seconds',
    label: 'settings.harness.connect',
    help: 'settings.harness.connectHint',
  },
  {
    name: 'llm_write_timeout_seconds',
    label: 'settings.harness.send',
    help: 'settings.harness.sendHint',
  },
  {
    name: 'llm_pool_timeout_seconds',
    label: 'settings.harness.connectionWait',
    help: 'settings.harness.connectionWaitHint',
  },
]

const TOOLS: LimitRow[] = [
  {
    name: 'web_search_max_results',
    label: 'settings.harness.searchResults',
    help: 'settings.harness.searchResultsHint',
  },
  {
    name: 'imagegen_timeout_seconds',
    label: 'settings.harness.imageWait',
    help: 'settings.harness.imageWaitHint',
  },
  {
    name: 'videogen_timeout_seconds',
    label: 'settings.harness.videoWait',
    help: 'settings.harness.videoWaitHint',
  },
]

/** Only what differs from the server, so saving one limit never fixes the others. */
type Changes = Partial<Record<Limit, number>>
const UNCHANGED: Changes = {}
type Payload = {
  settings: Record<Limit, number>
  bounds: Record<Limit, [number, number]>
  locked: Limit[]
}

/**
 * How often DeepTutor tries again and how long it waits, for every provider.
 *
 * These belong to the deployment, so ordinary users only see the one that is
 * theirs: when their own page reconnects to a quiet reply.
 */
export function HarnessLimits() {
  const { t } = useTranslation()
  const { hideAdminOnly } = useSettingsAccess()
  const [payload, setPayload] = useState<Payload | null>(null)
  const [failed, setFailed] = useState(false)
  const saved = useCallback((changes: SetStateAction<Changes>) => {
    if (typeof changes !== 'function')
      setPayload(
        current => current && { ...current, settings: { ...current.settings, ...changes } }
      )
  }, [])
  const [changes, edit] = useStagedSettings<Changes>('harness', UNCHANGED, saved)

  const load = useCallback(async () => {
    setFailed(false)
    try {
      const response = await apiFetch(apiUrl(EXTENSION_ENDPOINTS.harness))
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      setPayload((await response.json()) as Payload)
    } catch {
      setFailed(true)
    }
  }, [])
  useEffect(() => {
    if (!hideAdminOnly) void load()
  }, [hideAdminOnly, load])

  const rows = (list: LimitRow[]) =>
    payload &&
    list.map(({ name, label, help }) => {
      const locked = payload.locked.includes(name)
      const [min, max] = payload.bounds[name]
      return (
        <NumberRow
          key={name}
          label={t(label)}
          help={locked ? t('settings.harness.locked') : t(help)}
          value={changes[name] ?? payload.settings[name]}
          onChange={value =>
            edit(({ [name]: _previous, ...others }) =>
              value === payload.settings[name] ? others : { ...others, [name]: value }
            )
          }
          min={min}
          max={max}
          disabled={locked}
        />
      )
    })

  return (
    <>
      <SettingSection
        title={t('settings.harness.title')}
        description={hideAdminOnly ? undefined : t('settings.harness.hint')}
      >
        {failed && (
          <p role="alert" className="py-3 text-[13px] text-[var(--muted-foreground)]">
            {t('Failed to load settings.')}{' '}
            <button
              type="button"
              className="underline underline-offset-4"
              onClick={() => void load()}
            >
              {t('Retry')}
            </button>
          </p>
        )}
        {rows(RELIABILITY)}
        <ChatResponseTimeoutRow />
      </SettingSection>
      {payload && (
        <>
          <SettingSection
            title={t('settings.harness.connection')}
            description={t('settings.harness.connectionHint')}
          >
            {rows(CONNECTION)}
          </SettingSection>
          <SettingSection title={t('settings.harness.tools')}>{rows(TOOLS)}</SettingSection>
        </>
      )}
    </>
  )
}
