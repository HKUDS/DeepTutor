'use client'

import { useEffect, useState } from 'react'
import { Archive, Bookmark, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Dialog } from '@/shared/ui/Dialog'
import {
  archiveDuplicates,
  archivedDuplicates,
  previewDuplicates,
  previewSimilar,
  restoreDuplicate,
  PracticeRequestError,
  type DuplicateScope,
  type DuplicateGroup,
  type ArchivedDuplicate,
} from '@/lib/practice-api'
import { SOURCE_LABELS } from './QuestionCard'

const button =
  'inline-flex items-center justify-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm hover:opacity-80 disabled:opacity-50'
const primary = button + ' bg-foreground text-background'
const date = (seconds: number) => new Date(seconds * 1000).toLocaleString()

function Source({
  card,
}: {
  card: Pick<ArchivedDuplicate, 'id' | 'created_at' | 'title' | 'source'>
}) {
  const { t } = useTranslation()
  return (
    <span className="text-sm font-medium [overflow-wrap:anywhere]">
      {t(SOURCE_LABELS[card.source])} · {card.title && card.title + ' · '}
      {date(card.created_at)} · #{card.id}
    </span>
  )
}

function Matches({
  group,
  busy,
  onArchive,
}: {
  group: DuplicateGroup
  busy: boolean
  onArchive: (ids: number[]) => void
}) {
  const { t } = useTranslation()
  const [ids, setIds] = useState<number[]>([])
  const [confirm, setConfirm] = useState(false)
  const due = group.cards.filter(c => ids.includes(c.id) && c.due).length
  return (
    <section className="rounded-xl border border-border p-3 [overflow-wrap:anywhere]">
      {group.similarity !== undefined && (
        <p className="mb-2 text-xs font-medium text-muted-foreground">
          {t('Same type, options and answer · Text similarity {{score}}%', {
            score: Math.round(group.similarity * 100),
          })}
        </p>
      )}
      {!group.cards[0]?.question && (
        <p className="whitespace-pre-wrap text-sm font-semibold">{group.question}</p>
      )}
      {Object.entries(group.options).map(([key, text]) => (
        <p key={key} className="whitespace-pre-wrap text-sm">
          {key}. {text}
        </p>
      ))}
      <p className="mt-1 whitespace-pre-wrap text-xs text-muted-foreground">
        {t('Correct Answer')} · {group.correct_answer}
      </p>
      <fieldset className="my-3 space-y-1" disabled={busy || confirm}>
        <legend className="mb-1 text-xs font-medium">
          {t('Select copies to archive. Keep at least one.')}
        </legend>
        {group.cards.map(card => {
          const selected = ids.includes(card.id)
          return (
            <label
              key={card.id}
              className={`flex items-start gap-2 rounded-lg border p-2 ${selected ? 'border-primary bg-primary/5' : 'border-transparent bg-muted/50'}`}
            >
              <input
                type="checkbox"
                className="mt-1"
                checked={selected}
                disabled={!selected && (ids.length === group.cards.length - 1 || ids.length >= 500)}
                onChange={() => {
                  setIds(selected ? ids.filter(id => id !== card.id) : [...ids, card.id])
                }}
              />
              <span className="min-w-0">
                {card.question && (
                  <span className="block whitespace-pre-wrap text-sm font-semibold">
                    {card.question}
                  </span>
                )}
                <Source card={card} />
                {card.bookmarked && (
                  <Bookmark className="ml-1 inline" size={14} aria-label={t('Bookmarked')} />
                )}
                <span className="mt-1 block text-xs leading-5 text-muted-foreground">
                  {t('Attempts {{attempts}} · Reviews {{reviews}}', {
                    attempts: card.attempts,
                    reviews: card.reviews,
                  })}{' '}
                  ·{' '}
                  {card.graded
                    ? t('Accuracy: {{rate}}%', {
                        rate: Math.round((100 * card.correct) / card.graded),
                      })
                    : t('Not graded')}
                </span>
                <span
                  className={`block text-xs ${card.due ? 'font-medium text-amber-700 dark:text-amber-400' : 'text-muted-foreground'}`}
                >
                  {t('Next review: {{date}}', { date: date(card.due_at) })}
                </span>
              </span>
            </label>
          )
        })}
      </fieldset>
      {confirm && (
        <p role="status" className="mb-2 text-sm">
          {t(
            'Archive these cards? {{due}} of {{total}} due now. History is kept. You can restore them anytime.',
            {
              total: ids.length,
              due,
            }
          )}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        {confirm && (
          <button
            type="button"
            className={button}
            disabled={busy}
            onClick={() => setConfirm(false)}
          >
            {t('Cancel')}
          </button>
        )}
        <button
          type="button"
          className={primary}
          disabled={busy || !ids.length}
          onClick={() => (confirm ? onArchive(ids) : setConfirm(true))}
        >
          <Archive size={14} />
          {confirm ? t('Confirm') : t('Archive')} ({ids.length})
        </button>
      </div>
    </section>
  )
}

export default function DuplicateReview({
  scope,
  onClose,
  onChanged,
}: {
  scope: DuplicateScope
  onClose: () => void
  onChanged: () => Promise<void>
}) {
  const { t } = useTranslation()
  const [archiveView, setArchiveView] = useState(false)
  const [similar, setSimilar] = useState(false)
  const [groups, setGroups] = useState<DuplicateGroup[]>([])
  const [archive, setArchive] = useState<ArchivedDuplicate[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        if (archiveView) {
          const rows = await archivedDuplicates()
          if (active) setArchive(rows)
        } else {
          const matches = await previewDuplicates(scope)
          if (active) setGroups(matches)
        }
      } catch (err) {
        if (active) setError((err as Error).message)
      } finally {
        if (active) setLoading(false)
      }
    }
    void load()
    return () => {
      active = false
    }
  }, [scope, archiveView, revision])

  // Embedding is deliberately started by a click, never an effect or a refresh.
  async function compareSimilar() {
    setSaving(true)
    setLoading(true)
    try {
      const candidates = await previewSimilar(scope)
      setGroups(candidates)
      setSimilar(true)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setLoading(false)
      setSaving(false)
    }
  }

  function reload(showArchive: boolean) {
    setSimilar(false)
    setLoading(true)
    setError('')
    setArchiveView(showArchive)
    setRevision(v => v + 1)
  }
  async function save(action: () => Promise<unknown>) {
    setSaving(true)
    try {
      await action()
      await onChanged()
      reload(archiveView)
    } catch (err) {
      setError(
        err instanceof PracticeRequestError && err.status === 409
          ? t('Cards changed. Refresh and review again.')
          : (err as Error).message
      )
    } finally {
      setSaving(false)
    }
  }
  return (
    <Dialog
      open
      title={t('Find duplicates')}
      size="lg"
      closeLabel={t('Close')}
      busy={saving}
      onClose={onClose}
      footer={
        <button className={button} type="button" onClick={onClose} disabled={saving}>
          {t('Done')}
        </button>
      }
    >
      <div className="mb-3 flex flex-wrap gap-2">
        <button
          type="button"
          aria-pressed={!archiveView && !similar}
          disabled={saving}
          className={archiveView || similar ? button : primary}
          onClick={() => reload(false)}
        >
          {t('Exact matches')}
        </button>
        <button
          type="button"
          aria-pressed={archiveView}
          disabled={saving}
          className={archiveView ? primary : button}
          onClick={() => reload(true)}
        >
          {t('Archived')}
        </button>
      </div>
      {error ? (
        <div role="alert" className="space-y-2 text-sm">
          <p>{error}</p>
          <button className={button} type="button" onClick={() => reload(archiveView)}>
            {t('Refresh')}
          </button>
        </div>
      ) : loading ? (
        <p role="status">{t('Loading')}</p>
      ) : archiveView ? (
        <div className="space-y-2">
          {archive.length === 0 && <p>{t('Nothing is archived yet.')}</p>}
          {archive.map(card => (
            <div
              key={card.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border p-3"
            >
              <div className="min-w-0 flex-1 basis-52">
                <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{card.question}</p>
                {card.question && (
                  <span className="block whitespace-pre-wrap text-sm font-semibold">
                    {card.question}
                  </span>
                )}
                <Source card={card} />
              </div>
              <button
                className={button}
                disabled={saving}
                type="button"
                onClick={() => void save(() => restoreDuplicate(card))}
              >
                <RotateCcw size={14} />
                {t('Restore')}
              </button>
            </div>
          ))}
        </div>
      ) : (
        <div className="space-y-3">
          {similar ? (
            <p className="text-sm font-medium">{t('Similar questions')}</p>
          ) : (
            <>
              <p className="text-sm text-muted-foreground">
                {t('Same type, question, options and answer across all filtered pages.')}
              </p>
              <div className="flex flex-wrap items-center gap-2 rounded-lg bg-muted/50 p-3">
                <p className="min-w-40 flex-1 text-xs text-muted-foreground">
                  {t(
                    'Compare up to 128 cards. Only question text goes to your embedding provider. Review each pair before archiving.'
                  )}
                </p>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void compareSimilar()}
                  className={button}
                >
                  {t('Similar questions')}
                </button>
              </div>
            </>
          )}
          {groups.length === 0 && <p role="status">{t('No duplicates found.')}</p>}
          {groups.map(group => (
            <Matches
              key={group.token}
              group={group}
              busy={saving}
              onArchive={ids =>
                void save(() =>
                  similar
                    ? archiveDuplicates(
                        scope,
                        group.token,
                        ids,
                        group.cards.find(c => !ids.includes(c.id))?.id
                      )
                    : archiveDuplicates(scope, group.token, ids)
                )
              }
            />
          ))}
        </div>
      )}
    </Dialog>
  )
}
