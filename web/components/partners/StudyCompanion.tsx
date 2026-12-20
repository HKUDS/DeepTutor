'use client'

import Link from 'next/link'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, CalendarDays, ChevronDown, Loader2, Moon, Plus, X } from 'lucide-react'
import { browserStorage } from '@/shared/storage'
import { ChannelBar, ChannelNotes } from '@/components/partners/StudyChannels'
import PartnerChat from '@/components/partners/PartnerChat'
import { CheckIns } from '@/components/partners/CheckIns'
import {
  companionApi,
  type Agreement,
  type CompanionState,
  type ContactSettings,
  type StudyChannel,
} from '@/lib/companion-api'

const field =
  'mt-1.5 block w-full min-w-0 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-2 text-[13px] text-[var(--foreground)]'
const action =
  'rounded-lg bg-[var(--primary)] px-3.5 py-2 text-xs font-medium text-[var(--primary-foreground)] disabled:opacity-60'
const muted = 'text-xs leading-5 text-[var(--muted-foreground)]'
const link =
  'rounded px-1 py-1 font-medium hover:text-[var(--foreground)] hover:underline disabled:opacity-50'

function AgreementEditor({
  item,
  zone,
  onSave,
  onClose,
  busy,
}: {
  item?: Agreement
  zone: string
  busy: boolean
  onClose: () => void
  onSave: (data: Partial<Agreement>) => void
}) {
  const { t, i18n } = useTranslation()
  const [frequency, setFrequency] = useState<Agreement['frequency']>(item?.frequency ?? 'daily')
  const [days, setDays] = useState<number[]>(item?.weekdays.length ? item.weekdays : [0])
  return (
    <form
      className="grid gap-3 border-y border-[var(--border)] py-4 text-xs"
      onSubmit={event => {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        onSave({
          ...(item ? { agreement_id: item.agreement_id } : {}),
          content: String(form.get('content')).trim(),
          ...(form.get('conditional')
            ? { delivery: 'conditional' }
            : item?.delivery === 'conditional'
              ? { delivery: 'required' }
              : {}),
          frequency,
          at: String(form.get('at')),
          timezone: String(form.get('timezone')).trim(),
          weekdays: frequency === 'weekly' ? days : [],
        })
      }}
    >
      <label>
        {t('Study task')}
        <textarea
          className={field}
          name="content"
          required
          maxLength={500}
          defaultValue={item?.content}
          rows={2}
          placeholder={t('One practice question on matrix rank')}
        />
      </label>
      <label className="flex items-start gap-2 leading-4">
        <input
          className="mt-0.5"
          type="checkbox"
          name="conditional"
          defaultChecked={item?.delivery === 'conditional'}
        />
        {t('Notify only when needed')}
      </label>
      <label>
        {t('Repeat')}
        <select
          className={field}
          value={frequency}
          onChange={e => setFrequency(e.target.value as Agreement['frequency'])}
        >
          <option value="once">{t('Once')}</option>
          <option value="daily">{t('Daily')}</option>
          <option value="weekly">{t('Weekly')}</option>
        </select>
      </label>
      {frequency === 'weekly' && (
        <div className="flex justify-between gap-1">
          {Array.from({ length: 7 }, (_, day) => (
            <button
              key={day}
              type="button"
              aria-pressed={days.includes(day)}
              className="rounded-md px-2 py-2 aria-pressed:bg-[var(--primary)] aria-pressed:text-[var(--primary-foreground)]"
              onClick={() =>
                setDays(days.includes(day) ? days.filter(d => d !== day) : [...days, day])
              }
            >
              {new Date(2024, 0, 1 + day).toLocaleDateString(i18n.language, { weekday: 'narrow' })}
            </button>
          ))}
        </div>
      )}
      <label>
        {t('Local time')}
        <input
          key={frequency}
          type={frequency === 'once' ? 'datetime-local' : 'time'}
          required
          name="at"
          defaultValue={
            frequency === 'once'
              ? item?.frequency === 'once'
                ? item.at.slice(0, 16)
                : ''
              : item && item.frequency !== 'once'
                ? item.at
                : '20:00'
          }
          className={field}
        />
      </label>
      <label>
        {t('Time zone')}
        <input
          name="timezone"
          list="study-zones"
          className={field}
          defaultValue={item?.timezone || zone}
          required
        />
      </label>
      <div className="flex items-center gap-3">
        <button
          type="submit"
          disabled={busy || (frequency === 'weekly' && !days.length)}
          className={action}
        >
          {t('Save agreement')}
        </button>
        <button type="button" className={link} onClick={onClose}>
          {t('Cancel')}
        </button>
      </div>
    </form>
  )
}

function Preferences({
  state,
  busy,
  onSave,
}: {
  state: CompanionState
  busy: boolean
  onSave: (settings: ContactSettings) => void
}) {
  const { t } = useTranslation()
  const settings = state.settings
  const last = state.last_delivery
  const status: Record<string, string> = {
    none: t('Saved in its channel'),
    pending: t('Waiting for IM'),
    sending: t('Sending to IM'),
    retry: t('IM retry pending'),
    delivered: t('Sent to IM'),
    unknown: t('IM delivery unknown'),
    failed: t('IM delivery failed'),
    cancelled: t('IM notification cancelled'),
  }
  return (
    <details className="mt-5 border-t border-[var(--border)] pt-4" open>
      <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold">
        <Moon size={15} />
        {t('Contact preferences')}
        <ChevronDown size={15} className="ml-auto" />
      </summary>
      <form
        className="mt-4 grid gap-3 text-xs"
        onSubmit={event => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          onSave({
            paused: data.has('paused'),
            daily_cap: Number(data.get('daily_cap')),
            timezone: String(data.get('timezone')).trim(),
            quiet_start: String(data.get('quiet_start')),
            quiet_end: String(data.get('quiet_end')),
          })
        }}
      >
        <label className="flex items-center gap-2">
          <input type="checkbox" name="paused" defaultChecked={settings.paused} />
          {t('Pause all proactive messages')}
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label>
            {t('Quiet from')}
            <input
              className={field}
              type="time"
              name="quiet_start"
              required
              defaultValue={settings.quiet_start}
            />
          </label>
          <label>
            {t('Quiet until')}
            <input
              className={field}
              type="time"
              name="quiet_end"
              required
              defaultValue={settings.quiet_end}
            />
          </label>
        </div>
        <div className="grid grid-cols-[2fr_1fr] gap-2">
          <label>
            {t('Time zone')}
            <input
              list="study-zones"
              className={field}
              name="timezone"
              required
              defaultValue={settings.timezone}
            />
          </label>
          <label>
            {t('Daily limit')}
            <input
              className={field}
              name="daily_cap"
              type="number"
              min="1"
              max="50"
              required
              defaultValue={settings.daily_cap}
            />
          </label>
        </div>
        <Link
          className="w-fit text-[var(--primary)] hover:underline"
          href={'/partners/' + encodeURIComponent(state.companion_id) + '?tab=channels'}
        >
          {t('companion.channels.title')}
        </Link>
        <button type="submit" className={action + ' w-fit'} disabled={busy}>
          {t('Save settings')}
        </button>
        {last && (
          <p className={muted}>
            {t('Latest message')} ·{' '}
            <span>{status[last.im_status] || t('IM delivery unknown')}</span>
          </p>
        )}
      </form>
    </details>
  )
}

function Plan({
  state,
  refresh,
  channel,
  select,
}: {
  state: CompanionState
  refresh: () => Promise<void>
  channel: StudyChannel
  select: (topic: string) => void
}) {
  const { t, i18n } = useTranslation()
  const main = channel.topic === state.main_session_key
  const { history_search: historySearch, ...contact } = state.settings
  const visible = (item: { topic?: string }) =>
    main
      ? !state.channels?.some(c => c.topic === item.topic && c.archived)
      : item.topic === channel.topic
  const agreements = state.agreements.filter(visible)
  const tasks = state.tasks?.filter(visible) ?? []
  function source(topic?: string) {
    if (!main || !topic || topic === channel.topic) return null
    const target = state.channels?.find(c => c.topic === topic)
    if (!target) return null
    return (
      <button
        type="button"
        aria-label={t('Open') + ' ' + target.name}
        className={link + ' max-w-36 truncate text-[var(--primary)]'}
        onClick={() => select(target.topic)}
      >
        # {target.name}
      </button>
    )
  }
  const [edit, setEdit] = useState<Agreement | 'new' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirm, setConfirm] = useState('')
  const save = async (work: () => Promise<unknown>, close = true, permission = false) => {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await work()
      if (close) {
        setEdit(null)
        setConfirm('')
      }
      await refresh()
      setNotice(
        result && typeof result === 'object' && 'outcome' in result && result.outcome === 'exists'
          ? t('This agreement already exists.')
          : t('Saved')
      )
    } catch (e) {
      setError(
        e instanceof Error && e.message === '409'
          ? permission
            ? t('Could not save this permission. Refresh and try again.')
            : t('An existing scheduled task already covers this agreement.')
          : close
            ? t('Check the time and time zone, then try again.')
            : t('Failed to save.')
      )
    } finally {
      setBusy(false)
    }
  }
  const labels = { once: t('Once'), daily: t('Daily'), weekly: t('Weekly') }
  const sources = {
    chat: t('Chat'),
    companion: t('Study companion'),
    list: t('Manual'),
    migrated: t('Scheduled task'),
  }
  const begin = (item: Agreement | 'new') => {
    setNotice('')
    setError('')
    setConfirm('')
    setEdit(item)
  }
  return (
    <>
      <ChannelNotes channel={channel} refresh={refresh} />
      <CheckIns state={state} channel={channel} refresh={refresh} />
      {tasks.length > 0 && (
        <section className="mb-5 border-b border-[var(--border)] pb-3">
          <h2 className="mb-2 text-sm font-semibold">{t('Scheduled tasks')}</h2>
          {tasks.map(task => (
            <div key={task.id} className="flex items-center gap-2 py-1 text-xs">
              <span className="min-w-0 flex-1 break-words">{task.name}</span>
              {!task.enabled && t('Paused')}
              {source(task.topic)}
            </div>
          ))}
        </section>
      )}
      <div className="mb-3 flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">
          {t('Agreements')} <span className={muted}>{agreements.length}</span>
        </h2>
        <button
          className="flex items-center gap-1 rounded-md px-2 py-1.5 text-xs font-medium text-[var(--primary)] hover:bg-[var(--muted)]"
          onClick={() => begin('new')}
        >
          <Plus size={14} />
          {t('New agreement')}
        </button>
      </div>
      {error ? (
        <p role="alert" className="mb-3 text-xs text-red-600 dark:text-red-400">
          {error}
        </p>
      ) : (
        notice && (
          <p className={muted} role="status">
            {notice}
          </p>
        )
      )}
      {edit && (
        <AgreementEditor
          key={edit === 'new' ? 'new' : edit.agreement_id}
          item={edit === 'new' ? undefined : edit}
          zone={state.settings.timezone}
          busy={busy}
          onClose={() => setEdit(null)}
          onSave={data =>
            save(() =>
              companionApi.change(edit === 'new' ? 'create' : 'update', {
                ...data,
                ...(state.channels ? { topic: edit === 'new' ? channel.topic : edit.topic } : {}),
              })
            )
          }
        />
      )}
      {!agreements.length && !edit && (
        <p className={muted}>
          {t('Try asking me to send you a practice question every evening at eight.')}
        </p>
      )}
      {agreements.map(item => {
        const active = item.status === 'active'
        const id = item.agreement_id
        const run = (action: 'cancel' | 'resume' | 'pause') =>
          save(() =>
            companionApi.change(action, {
              agreement_id: id,
              ...(item.topic ? { topic: item.topic } : {}),
            })
          )
        const local = item.next_run
          ? new Date(item.next_run).toLocaleString(i18n.language, {
              timeZone: item.timezone,
              month: 'short',
              day: 'numeric',
              hour: '2-digit',
              minute: '2-digit',
              hour12: false,
            })
          : item.at
        return (
          <article key={id} className="border-t border-[var(--border)] py-3">
            <div className={'flex items-center gap-2 ' + muted}>
              <span
                className={
                  'size-1.5 rounded-full ' +
                  (active && !state.settings.paused
                    ? 'bg-emerald-500'
                    : 'bg-[var(--muted-foreground)]')
                }
              />
              {labels[item.frequency]} · {sources[item.source]} {source(item.topic)}
              {item.delivery === 'conditional' && <> · {t('Notify only when needed')}</>}
            </div>
            <h3 className="my-1 break-words text-sm font-medium">{item.content}</h3>
            <p className={muted + ' tabular-nums'}>
              {active && !state.settings.paused ? t('Next run') : t('Paused')} · {local} ·{' '}
              {item.timezone}
            </p>
            <div className={'mt-1 flex flex-wrap items-center gap-2 ' + muted}>
              {confirm === id ? (
                <>
                  <button
                    disabled={busy}
                    className={link + ' text-red-600'}
                    onClick={() => run('cancel')}
                  >
                    {t('Confirm cancellation')}
                  </button>
                  <button className={link} onClick={() => setConfirm('')}>
                    {t('Keep')}
                  </button>
                </>
              ) : (
                <>
                  {active &&
                    item.next_run &&
                    item.revision !== undefined &&
                    item.topic === channel.topic &&
                    item.can_authorize_once && (
                      <button
                        disabled={busy}
                        className={link}
                        onClick={() => save(() => companionApi.allowOnce(item), false, true)}
                      >
                        {t('Allow one follow-up next time')}
                      </button>
                    )}
                  <button disabled={busy} className={link} onClick={() => begin(item)}>
                    {t('Edit')}
                  </button>
                  <button
                    disabled={busy}
                    className={link}
                    onClick={() => run(active ? 'pause' : 'resume')}
                  >
                    {active ? t('Pause') : t('Resume')}
                  </button>
                  <button disabled={busy} className={link} onClick={() => setConfirm(id)}>
                    {t('Cancel agreement')}
                  </button>
                </>
              )}
            </div>
          </article>
        )
      })}
      <section className="mt-5 border-t border-[var(--border)] pt-4">
        <button
          type="button"
          role="switch"
          aria-checked={historySearch}
          aria-describedby="companion-history-help"
          disabled={busy}
          onClick={() =>
            save(() => companionApi.saveSettings({ history_search: !historySearch }), false)
          }
          className="flex w-full items-center justify-between gap-3 text-left text-sm font-semibold disabled:opacity-60"
        >
          {t('Search past conversations')}
          <span
            aria-hidden="true"
            className={
              'flex h-5 w-9 shrink-0 rounded-full p-0.5 ' +
              (historySearch ? 'justify-end bg-[var(--primary)]' : 'bg-[var(--muted-foreground)]')
            }
          >
            <span className="size-4 rounded-full bg-white" />
          </span>
        </button>
        <p id="companion-history-help" className={muted + ' mt-2'}>
          {t(
            'Allow your companion to search Chat and other channels during conversations and scheduled tasks.'
          )}
        </p>
      </section>
      <Preferences
        state={state}
        key={JSON.stringify(contact)}
        busy={busy}
        onSave={settings => save(() => companionApi.saveSettings(settings), false)}
      />
      <datalist id="study-zones">
        {Intl.supportedValuesOf?.('timeZone').map(z => (
          <option key={z} value={z} />
        ))}
      </datalist>
    </>
  )
}

export default function StudyCompanion() {
  const { t } = useTranslation()
  const [state, setState] = useState<CompanionState | null>(null)
  const [error, setError] = useState(false)
  const [mobilePlan, setMobilePlan] = useState(false)
  const request = useRef(0)
  const [selection, setSelection] = useState('')
  const current =
    state?.channels?.find(c => c.topic === selection && !c.archived) ??
    state?.channels?.[0] ??
    (state
      ? {
          topic: state.main_session_key,
          name: '',
          notes: '',
          archived: false,
          unread_count: state.unread_count,
          latest_unread: state.latest_unread,
        }
      : null)
  function select(topic: string) {
    setSelection(topic)
    setMobilePlan(false)
    const url = new URL(window.location.href)
    if (url.searchParams.has('session')) {
      url.searchParams.delete('session')
      window.history.replaceState(window.history.state, '', url)
    }
    if (state) browserStorage.writeRaw('session', 'companion:' + state.companion_id, topic)
  }
  const refresh = useCallback(async (open = false) => {
    const token = ++request.current
    const next = await (open ? companionApi.open() : companionApi.state())
    if (request.current !== token) return
    if (!next.companion_id) throw new Error('Companion unavailable')
    if (open) {
      const linked = new URL(window.location.href).searchParams
        .get('session')
        ?.replace(/^companion_/, 'companion:')
      const initial =
        linked ||
        browserStorage.readRaw('session', 'companion:' + next.companion_id) ||
        next.main_session_key
      setSelection(previous => previous || initial)
    }
    setState(next)
    setError(false)
  }, [])
  useEffect(() => {
    let active = true
    // React 严格模式会先挂载再清理一次，避免重复发起开通请求。
    queueMicrotask(() => {
      if (active) void refresh(true).catch(() => setError(true))
    })
    return () => {
      active = false
    }
  }, [refresh])
  useEffect(() => {
    // 首次开通完成前，查询状态可能仍返回空学伴。
    if (!state?.companion_id) return
    const sync = () => {
      if (document.visibilityState === 'visible') void refresh().catch(() => setError(true))
    }
    const timer = window.setInterval(sync, 15000)
    window.addEventListener('focus', sync)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', sync)
    }
  }, [refresh, state?.companion_id])
  const acknowledge = useCallback(
    (id: string) => {
      void companionApi
        .read(id)
        .then(() => refresh())
        .catch(() => setError(true))
    },
    [refresh]
  )
  const onBusy = useCallback(
    (busy: boolean) => {
      if (!busy) void refresh().catch(() => setError(true))
    },
    [refresh]
  )
  const plan = (
    <button
      type="button"
      className="ml-auto flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-2 text-xs lg:hidden"
      aria-expanded={mobilePlan}
      onClick={() => setMobilePlan(!mobilePlan)}
    >
      {mobilePlan ? <X size={15} /> : <CalendarDays size={15} />}
      {mobilePlan ? t('Back to chat') : t('Agreements')}
    </button>
  )
  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex shrink-0 items-center gap-3 border-b border-[var(--border)] px-5 py-3">
        <Link
          href="/partners"
          aria-label={t('Partners')}
          className="rounded-lg p-2 hover:bg-[var(--muted)]"
        >
          <ArrowLeft size={16} />
        </Link>
        <h1 className="text-[16px] font-semibold">{t('My study companion')}</h1>
        {state?.settings.paused && <span className={muted}>{t('Paused')}</span>}
        {state && plan}
      </header>
      {error && (
        <div role="alert" className="flex items-center justify-center gap-3 py-3 text-sm">
          {t('Could not refresh the conversation.')}
          <button
            type="button"
            className={link}
            onClick={() => void refresh(true).catch(() => setError(true))}
          >
            {t('Retry')}
          </button>
        </div>
      )}
      {state?.channels && current && (
        <ChannelBar channels={state.channels} current={current} select={select} refresh={refresh} />
      )}
      {state && current ? (
        <div className="flex min-h-0 flex-1">
          <section
            className={(mobilePlan ? 'hidden lg:block ' : '') + 'min-h-0 min-w-0 flex-1 py-2'}
          >
            <PartnerChat
              partnerId={state.companion_id}
              partnerName={state.name === 'Companion' ? t('Study companion') : state.name}
              key={current.topic}
              sessionKey={current.topic}
              isCompanion
              embedded
              sharedAcrossBrowsers
              onBusyChange={onBusy}
              unreadMessageId={mobilePlan ? null : current.latest_unread}
              onDeliveryRead={acknowledge}
            />
          </section>
          <aside
            className={
              (mobilePlan ? 'block ' : 'hidden lg:block ') +
              'w-full overflow-y-auto border-[var(--border)] bg-[var(--muted)]/20 px-5 py-5 lg:w-[340px] lg:border-l'
            }
          >
            <Plan
              key={current.topic}
              state={state}
              refresh={refresh}
              channel={current}
              select={select}
            />
          </aside>
        </div>
      ) : (
        !error && <Loader2 className="m-auto size-5 animate-spin" aria-label={t('Loading')} />
      )}
    </div>
  )
}
