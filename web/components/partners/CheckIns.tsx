'use client'

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Plus } from 'lucide-react'
import { companionApi, type CompanionState, type StudyChannel } from '@/lib/companion-api'

const field =
  'block mt-1.5 w-full min-w-0 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-2 text-[13px] text-[var(--foreground)]'
const link = 'rounded py-1 font-medium text-[var(--primary)] hover:underline disabled:opacity-50'
const muted = 'text-xs leading-5 text-[var(--muted-foreground)]'

export function CheckIns({
  state,
  channel,
  refresh,
}: {
  state: CompanionState
  channel: StudyChannel
  refresh: () => Promise<void>
}) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const topic = channel.topic
  const zone = state.settings.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone
  const current = state.attention?.filter(item => item.topic === topic) ?? []
  const once = state.follow_ups?.filter(item => item.topic === topic) ?? []
  const stamp = (ms: number, timeZone = zone) =>
    new Date(ms).toLocaleString(i18n.language, {
      timeZone,
      month: 'short',
      day: 'numeric',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  async function save(work: () => Promise<unknown>, creating = false) {
    setError('')
    setBusy(true)
    try {
      await work()
      if (creating) setOpen(false)
      await refresh()
    } catch (e) {
      setError(
        e instanceof Error && e.message === '422'
          ? t('Check the time and time zone, then try again.')
          : t('Could not save this permission. Refresh and try again.')
      )
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="mb-4 border-b border-[var(--border)] pb-4 text-xs">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-base font-semibold">
          {t('Check-ins')} <span className={muted}>{once.length + current.length}</span>
        </h2>
        {!open && (
          <button
            className={link + ' flex items-center gap-1 px-2'}
            onClick={() => {
              setOpen(true)
              setError('')
            }}
          >
            <Plus size={14} />
            {t('New check-in')}
          </button>
        )}
      </div>
      {open && (
        <form
          className="mt-3 grid min-w-0 gap-3"
          onSubmit={e => {
            e.preventDefault()
            const data = new FormData(e.currentTarget)
            const input = {
              topic,
              content: String(data.get('purpose')).trim(),
              timezone: zone,
              at: String(data.get('at')),
              until: String(data.get('until')),
            }
            void save(() => companionApi.grantAttention(input), true)
          }}
        >
          <label>
            {t('What should I keep an eye on?')}
            <textarea name="purpose" className={field} rows={3} required maxLength={500} />
          </label>
          <label className="min-w-0">
            {t('Daily check')} · {zone}
            <input type="time" required name="at" className={field} defaultValue="09:00" />
          </label>
          <label className="min-w-0">
            {t('Permission ends')}
            <input type="datetime-local" required name="until" className={field} />
          </label>
          <p className={muted}>
            {t('I can check again sooner and contact you in this channel when needed.')}
          </p>
          <div className="flex flex-wrap gap-3">
            <button
              disabled={busy}
              className="rounded-lg bg-[var(--primary)] px-3 py-2 font-medium text-[var(--primary-foreground)] disabled:opacity-50"
            >
              {t('Allow check-ins')}
            </button>
            <button
              type="button"
              className={link}
              disabled={busy}
              onClick={() => {
                setOpen(false)
                setError('')
              }}
            >
              {t('Cancel')}
            </button>
          </div>
        </form>
      )}
      {error && (
        <p role="alert" className="my-2 text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
      {once.map(item => (
        <article key={item.source} className="mt-3 border-l-2 border-[var(--border)] pl-3">
          <h3 className="break-words text-sm font-medium">{item.content}</h3>
          <p className={muted}>
            {t('One follow-up')}
            {item.check_at_ms && ' · ' + stamp(item.check_at_ms) + ' · ' + zone}
          </p>
          <button
            disabled={busy}
            className={link}
            onClick={() => save(() => companionApi.revokeOnce(item))}
          >
            {t('Revoke permission')}
          </button>
        </article>
      ))}
      {current.map(item => {
        const paused = item.status === 'paused'
        return (
          <article key={item.id} className="mt-3 border-l-2 border-[var(--border)] pl-3">
            <h3 className="break-words text-sm font-medium">{item.content}</h3>
            <p className={muted}>
              {(paused || state.settings.paused) && t('Paused') + ' · '}
              {t('Daily check')} · {item.at} · {item.timezone}
            </p>
            {item.revisit_at_ms && (
              <p className={muted}>
                {t('Next check')} · {stamp(item.revisit_at_ms, item.timezone)}
              </p>
            )}
            <p className={muted}>
              {t('Permission ends')} · {stamp(item.until_ms, item.timezone)}
            </p>
            <div className="flex flex-wrap gap-x-3">
              <button
                className={link}
                disabled={busy}
                onClick={() =>
                  save(() => companionApi.changeAttention(item, paused ? 'resume' : 'pause'))
                }
              >
                {paused ? t('Resume') : t('Pause')}
              </button>
              <button
                className={link}
                disabled={busy}
                onClick={() => save(() => companionApi.changeAttention(item, 'revoke'))}
              >
                {t('Revoke permission')}
              </button>
            </div>
          </article>
        )
      })}
    </section>
  )
}
