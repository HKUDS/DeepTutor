'use client'

import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Archive, Hash, House, Pencil, Plus, RotateCcw } from 'lucide-react'
import Tooltip from '@/shared/ui/Tooltip'
import { companionApi, type StudyChannel } from '@/lib/companion-api'

const button =
  'inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg px-2.5 py-2 text-xs font-medium hover:bg-[var(--muted)] disabled:opacity-50'
const primary =
  button +
  ' bg-[var(--primary)] text-[var(--primary-foreground)] hover:opacity-90 hover:bg-[var(--primary)]'
const field =
  'min-w-0 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-sm focus:border-[var(--primary)]'
type ChannelAction = 'new' | 'rename' | 'archive' | 'restore'

export function ChannelBar({
  channels,
  current,
  select,
  refresh,
}: {
  channels: StudyChannel[]
  current: StudyChannel
  select: (topic: string) => void
  refresh: () => Promise<void>
}) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<ChannelAction | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const main = channels[0]
  const active = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    active.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [current.topic])
  const archived = channels.filter(c => c.archived)
  function show(action: ChannelAction | null) {
    setError('')
    setMode(action)
  }
  async function save(work: () => Promise<{ topic: string }>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const result = await work()
      await refresh()
      select(mode === 'archive' ? main.topic : result.topic)
      show(null)
    } catch (e) {
      setError(
        e instanceof Error && e.message === '409'
          ? t('Pause active plans and wait for current work to finish before archiving.')
          : t('Could not save channel.')
      )
    } finally {
      setBusy(false)
    }
  }
  const controls = [
    { action: 'new' as const, label: t('New channel'), Icon: Plus, visible: true },
    {
      action: 'rename' as const,
      label: t('Rename'),
      Icon: Pencil,
      visible: main.topic !== current.topic,
    },
    {
      action: 'archive' as const,
      label: t('Archive'),
      Icon: Archive,
      visible: main.topic !== current.topic,
    },
    {
      action: 'restore' as const,
      label: t('Archived channels'),
      Icon: RotateCcw,
      visible: archived.length > 0,
    },
  ]
  return (
    <div className="shrink-0 border-b border-[var(--border)] px-3 py-1.5">
      <div className="flex items-center gap-1.5">
        <nav
          aria-label={t('Study channels')}
          className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto"
        >
          {channels
            .filter(c => !c.archived)
            .map(c => {
              const selected = current.topic === c.topic
              return (
                <button
                  key={c.topic}
                  ref={selected ? active : null}
                  type="button"
                  disabled={busy}
                  aria-current={selected ? 'page' : undefined}
                  onClick={() => {
                    show(null)
                    select(c.topic)
                  }}
                  className={
                    button +
                    (selected
                      ? ' bg-[var(--muted)] text-[var(--primary)]'
                      : ' text-[var(--muted-foreground)]')
                  }
                >
                  {c === main ? <House size={14} /> : <Hash size={13} />}
                  <span className="max-w-44 truncate">{c.name || t('Main channel')}</span>
                  {c.unread_count > 0 && (
                    <span className="rounded-full bg-[var(--primary)] px-1.5 text-[10px] leading-4 text-[var(--primary-foreground)]">
                      {c.unread_count}
                    </span>
                  )}
                </button>
              )
            })}
        </nav>
        <div className="flex shrink-0 border-l border-[var(--border)] pl-1 text-[var(--muted-foreground)]">
          {controls.map(
            ({ action, label, Icon, visible }) =>
              visible && (
                <Tooltip key={action} label={label} suppressed={mode === action}>
                  <button
                    type="button"
                    aria-label={label}
                    className={button}
                    disabled={busy}
                    aria-expanded={mode === action}
                    onClick={() => show(mode === action ? null : action)}
                  >
                    <Icon size={15} />
                    {action === 'new' && <span className="hidden sm:inline">{label}</span>}
                  </button>
                </Tooltip>
              )
          )}
        </div>
      </div>
      {mode && (
        <div
          key={mode + current.topic}
          className="mt-1 border-t border-[var(--border)] px-1 py-2 text-sm"
        >
          {(mode === 'new' || mode === 'rename') && (
            <form
              className="flex flex-wrap items-center gap-2"
              onSubmit={event => {
                event.preventDefault()
                const name = String(new FormData(event.currentTarget).get('name')).trim()
                if (name)
                  void save(() =>
                    mode === 'new'
                      ? companionApi.createChannel(name)
                      : companionApi.editChannel(current.topic, { name })
                  )
              }}
            >
              <input
                autoFocus
                required
                name="name"
                maxLength={60}
                className={field + ' flex-1 sm:max-w-xs'}
                aria-label={t('Channel name')}
                placeholder={t('Channel name')}
                defaultValue={mode === 'rename' ? current.name : ''}
              />
              <button className={primary} disabled={busy}>
                {t('Save')}
              </button>
              <button type="button" className={button} onClick={() => show(null)}>
                {t('Cancel')}
              </button>
            </form>
          )}
          {mode === 'archive' && (
            <div className="flex flex-wrap items-center gap-2">
              <span>{t('Keep the history and hide this channel?')}</span>
              <button
                className={primary}
                disabled={busy}
                onClick={() =>
                  void save(() => companionApi.editChannel(current.topic, { archived: true }))
                }
              >
                {t('Archive channel')}
              </button>
              <button className={button} onClick={() => show(null)}>
                {t('Cancel')}
              </button>
            </div>
          )}
          {mode === 'restore' && (
            <div className="max-h-44 overflow-y-auto">
              {archived.map(c => (
                <div key={c.topic} className="flex items-center gap-3">
                  <span className="truncate">{c.name}</span>
                  <button
                    className={button}
                    disabled={busy}
                    onClick={() =>
                      void save(() => companionApi.editChannel(c.topic, { archived: false }))
                    }
                  >
                    {t('Restore')}
                  </button>
                </div>
              ))}
            </div>
          )}
          {error && (
            <p role="alert" className="mt-2 text-xs text-red-600">
              {error}
            </p>
          )}
        </div>
      )}
    </div>
  )
}

export function ChannelNotes({
  channel,
  refresh,
}: {
  channel: StudyChannel
  refresh: () => Promise<void>
}) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  async function save() {
    if (draft === null || busy) return
    setBusy(true)
    setError(false)
    try {
      await companionApi.editChannel(channel.topic, { notes: draft })
      await refresh()
      setDraft(null)
    } catch {
      setError(true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="mb-5 border-b border-[var(--border)] pb-4">
      <label className="block text-sm font-semibold">
        {t('Channel notes')}
        <textarea
          className={field + ' mt-2 block w-full font-normal'}
          rows={3}
          maxLength={4000}
          disabled={busy}
          placeholder={t('Progress, decisions and next steps')}
          value={draft ?? channel.notes}
          onChange={e => setDraft(e.currentTarget.value)}
        />
      </label>
      {draft !== null && (
        <div className="mt-2 flex gap-1">
          <button className={primary} disabled={busy} onClick={() => void save()}>
            {t('Save notes')}
          </button>
          <button
            className={button}
            disabled={busy}
            onClick={() => {
              setDraft(null)
              setError(false)
            }}
          >
            {t('Cancel')}
          </button>
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-xs text-red-600">
          {t('Could not save channel.')}
        </p>
      )}
    </section>
  )
}
