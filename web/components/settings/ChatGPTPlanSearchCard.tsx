'use client'

import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CHATGPT_PLAN_LABEL, requestChatGPTPlan, type PlanStatus } from '@/lib/chatgpt-plan'
import { subPanelClass } from './shared'

export function ChatGPTPlanSearchCard() {
  const { t } = useTranslation()
  const [status, setStatus] = useState<PlanStatus>()
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [query, setQuery] = useState('')
  const [previewResult, setPreviewResult] = useState<{
    accountId: string
    citations: { title: string; url: string }[]
  }>()
  const [testing, setTesting] = useState(false)
  const previewRequest = useRef<AbortController | null>(null)
  const [testError, setTestError] = useState<string>()
  useEffect(() => {
    let controller: AbortController | undefined
    const refresh = () => {
      controller?.abort()
      controller = new AbortController()
      const { signal } = controller
      void requestChatGPTPlan<PlanStatus>('status', 'GET', signal)
        .then(result => {
          if (!signal.aborted) setStatus(result)
        })
        .catch(() => {
          if (!signal.aborted) setStatus(undefined)
        })
    }
    refresh()
    window.addEventListener('focus', refresh)
    window.addEventListener('deeptutor:runtime-recovered', refresh)
    return () => {
      controller?.abort()
      previewRequest.current?.abort()
      window.removeEventListener('focus', refresh)
      window.removeEventListener('deeptutor:runtime-recovered', refresh)
    }
  }, [])
  if (!status?.connected || !status.sharing || status.pending || !status.active_account_id)
    return null
  const accountId = status.active_account_id
  const sources = previewResult?.accountId === accountId ? previewResult.citations : []
  const update = async (enabled: boolean) => {
    setBusy(true)
    setFailed(false)
    try {
      const next = await requestChatGPTPlan<PlanStatus>('web-search', 'POST', undefined, {
        account_id: accountId,
        enabled,
      })
      setStatus(current => (current?.active_account_id === accountId ? next : current))
      if (!enabled) setPreviewResult(undefined)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  const preview = async () => {
    const controller = new AbortController()
    previewRequest.current?.abort()
    previewRequest.current = controller
    setTesting(true)
    setPreviewResult(undefined)
    setTestError(undefined)
    try {
      const result = await requestChatGPTPlan<{ citations: { title: string; url: string }[] }>(
        'search-preview',
        'POST',
        controller.signal,
        {
          account_id: accountId,
          query: query.trim(),
        }
      )
      if (!controller.signal.aborted) {
        const citations = result.citations.filter(source => {
          try {
            return ['https:', 'http:'].includes(new URL(source.url).protocol)
          } catch {
            return false
          }
        })
        setPreviewResult({ accountId, citations })
      }
    } catch (reason) {
      if (!controller.signal.aborted)
        setTestError(reason instanceof Error ? reason.message : 'search_unavailable')
    } finally {
      if (previewRequest.current === controller) {
        previewRequest.current = null
        setTesting(false)
      }
    }
  }
  return (
    <section className={`${subPanelClass} mb-4 space-y-3 p-4`} aria-label={CHATGPT_PLAN_LABEL}>
      <h3 className="text-sm font-semibold">
        {CHATGPT_PLAN_LABEL} · {t('Web Search')}
      </h3>
      <label className="flex items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          checked={Boolean(status.web_search_enabled)}
          disabled={busy || testing}
          onChange={event => void update(event.target.checked)}
        />
        {t('Use ChatGPT Plan for web search in ChatGPT Plan chats')}
      </label>
      <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
        {t(
          'Web search requires an enabled Web Search tool and an eligible account and model. Search uses your ChatGPT plan; other models keep their configured search engine. Turning this off keeps ChatGPT Plan chats text-only.'
        )}
      </p>
      {status.web_search_enabled && (
        <div className="space-y-2 border-t border-[var(--border)] pt-3">
          <div className="flex flex-wrap gap-2">
            <input
              className="min-w-40 flex-1 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-sm"
              aria-label={t('Search')}
              placeholder={t('Search')}
              value={query}
              maxLength={2000}
              onChange={event => setQuery(event.target.value)}
            />
            <button
              type="button"
              className="rounded-lg border border-[var(--border)] px-3 py-2 text-sm"
              disabled={testing || busy || !query.trim()}
              onClick={() => void preview()}
            >
              {t(testing ? 'Testing...' : 'Test connection')}
            </button>
          </div>
          {testError && (
            <p role="alert" className="text-[13px] text-[var(--muted-foreground)]">
              {t(
                testError === 'select_plan_model'
                  ? 'Select a ChatGPT Plan model as the default language model before testing search.'
                  : 'ChatGPT Plan search is unavailable. Check your account, model and Search settings.'
              )}
            </p>
          )}
          {sources.length > 0 && (
            <ul className="space-y-1 text-sm">
              {sources.map((source, index) => (
                <li key={`${source.url}-${index}`}>
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noreferrer"
                    className="break-all text-[var(--primary)] underline"
                  >
                    {source.title || source.url}
                  </a>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {failed && (
        <p role="alert" className="text-sm text-red-500">
          {t('Could not update ChatGPT Plan search. Try again.')}
        </p>
      )}
    </section>
  )
}
