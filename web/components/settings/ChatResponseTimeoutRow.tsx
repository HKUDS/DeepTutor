'use client'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { NumberRow } from './NumberRow'
import { useSettings } from '@/features/settings/store/SettingsStore'
import { apiFetch, apiUrl } from '@/lib/api'
import {
  DEFAULT_CHAT_RESPONSE_TIMEOUT_SECONDS,
  MAX_CHAT_RESPONSE_TIMEOUT_SECONDS,
  MIN_CHAT_RESPONSE_TIMEOUT_SECONDS,
  clampChatResponseTimeout,
  writeStoredChatResponseTimeout,
} from '@/context/app-shell-storage'

/**
 * When this user's page reconnects to a reply that has gone quiet. A per-user
 * preference with its own endpoint, so anyone can adjust it. Mirrored to
 * localStorage, where the chat's idle check reads it.
 */
export default function ChatResponseTimeoutRow() {
  const { t } = useTranslation()
  const { registerExtension, pendingExtensionPayload, draftRevision } = useSettings()
  const [seconds, setSeconds] = useState<number>(DEFAULT_CHAT_RESPONSE_TIMEOUT_SECONDS)
  const [initial, setInitial] = useState<number>(DEFAULT_CHAT_RESPONSE_TIMEOUT_SECONDS)
  const [message, setMessage] = useState('')
  const [loaded, setLoaded] = useState(false)

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const response = await apiFetch(apiUrl('/api/settings'))
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        const data = (await response.json().catch(() => ({}))) as {
          ui?: { chat_response_timeout?: number }
        }
        const value = clampChatResponseTimeout(
          Number(data?.ui?.chat_response_timeout) || DEFAULT_CHAT_RESPONSE_TIMEOUT_SECONDS
        )
        if (cancelled) return
        const pending = pendingExtensionPayload('chat-timeout') as
          { chat_response_timeout?: number } | undefined
        setSeconds(pending?.chat_response_timeout ?? value)
        setInitial(value)
        setLoaded(true)
        writeStoredChatResponseTimeout(value)
      } catch (err) {
        if (!cancelled) setMessage(err instanceof Error ? err.message : String(err))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [draftRevision, pendingExtensionPayload])

  const dirty = loaded && seconds !== initial

  // Flush through the global Apply (top toolbar) instead of a local button.
  const secondsRef = useRef(seconds)
  secondsRef.current = seconds
  const save = useCallback(async () => {
    setMessage('')
    try {
      const value = clampChatResponseTimeout(secondsRef.current)
      const response = await apiFetch(apiUrl('/api/settings/chat-response-timeout'), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ chat_response_timeout: value }),
      })
      if (!response.ok) throw new Error(t('Failed to save.'))
      setSeconds(value)
      setInitial(value)
      writeStoredChatResponseTimeout(value)
    } catch (err) {
      setMessage(err instanceof Error ? err.message : String(err))
      throw err
    }
  }, [t])

  useEffect(() => {
    registerExtension('chat-timeout', {
      dirty,
      save,
      payload: loaded ? { chat_response_timeout: seconds } : null,
    })
    return () => registerExtension('chat-timeout', null)
  }, [dirty, loaded, save, seconds, registerExtension])

  return (
    <>
      <NumberRow
        label={t('settings.harness.reconnect')}
        help={t('settings.harness.reconnectHint')}
        value={seconds}
        onChange={setSeconds}
        min={MIN_CHAT_RESPONSE_TIMEOUT_SECONDS}
        max={MAX_CHAT_RESPONSE_TIMEOUT_SECONDS}
        disabled={!loaded}
      />
      {message && (
        <p role="alert" className="pb-3 text-[13px] text-[var(--muted-foreground)]">
          {message}
        </p>
      )}
    </>
  )
}
