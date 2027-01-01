'use client'

import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowUpRight, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { AgentSteps } from '@/components/eduhub/AgentSteps'
import {
  cardIsComplete,
  cardToSend,
  emptyCard,
  SkillCardFields,
  withSuggestion,
  type CardDraft,
} from '@/components/eduhub/SkillCardFields'
import { externalLink, GitHubApproval } from '@/components/feedback/GitHubApproval'
import { useGitHubConnection } from '@/components/feedback/useGitHubConnection'
import { useAppShell } from '@/context/AppShellContext'
import { feedbackGitHub, MY_ISSUES_URL, type FiledIssue } from '@/lib/feedback-api'
import { skillShare, skillShareProblem, type SkillShareReview } from '@/lib/skill-share-api'
import { isApiError } from '@/shared/api/errors'
import { Button } from '@/shared/ui/Button'
import { Dialog } from '@/shared/ui/Dialog'
import { InlineAlert } from '@/shared/ui/InlineAlert'

/** Why the skill cannot be shared as it is, if anything. */
const obstacle = (review: SkillShareReview | null) =>
  !review
    ? ''
    : review.keys.length
      ? 'skill_keys'
      : review.origin
        ? 'skill_not_yours'
        : review.fits
          ? ''
          : 'skill_too_large'

function FileList({ label, files }: { label: string; files: readonly string[] }) {
  return (
    <div className="grid gap-1.5">
      <span className="text-sm font-medium">{label}</span>
      <ul
        tabIndex={0}
        aria-label={label}
        className="max-h-28 overflow-y-auto rounded-lg border border-border bg-muted px-3 py-2 text-xs leading-5"
      >
        {files.map(file => (
          <li key={file} className="break-all">
            {file}
          </li>
        ))}
      </ul>
    </div>
  )
}

/**
 * Share one of the reader's own skills to EduHub under their GitHub name. A
 * model writes the entry; the reader checks it and sees every file first.
 */
export function ShareSkillDialog({ name, close }: { name: string; close: () => void }) {
  const { t } = useTranslation()
  const { language } = useAppShell()
  const github = useGitHubConnection()
  const { connection, setConnection, busy, problem, setProblem, run, connect, disconnect } = github
  const [review, setReview] = useState<SkillShareReview | null>(null)
  const [card, setCard] = useState<CardDraft | null>(null)
  const [suggestion, setSuggestion] = useState<'writing' | 'failed' | 'done'>('writing')
  const [notes, setNotes] = useState<readonly string[]>([])
  const [agreed, setAgreed] = useState(false)
  const [byAgent, setByAgent] = useState(false)
  const [filed, setFiled] = useState<FiledIssue | null>(null)

  const connected = connection?.state === 'connected'
  const waiting = connection?.state === 'waiting'
  const login = connected ? connection.login : ''
  const blocked = obstacle(review)
  const ready = review !== null && !blocked

  useEffect(() => {
    let stopped = false
    feedbackGitHub.read().then(
      found => {
        if (stopped) return
        setConnection(found)
        // Without a way to sign in from here, the reader's own agent still can.
        if (!found.available) setByAgent(true)
      },
      () => !stopped && setByAgent(true)
    )
    return () => {
      stopped = true
    }
  }, [setConnection])

  // Who is connected decides whether an imported skill is the reader's own.
  useEffect(() => {
    let stopped = false
    skillShare.review(name).then(
      found => {
        if (stopped) return
        setReview(found)
        setCard(current => current ?? emptyCard(found.license))
      },
      error => !stopped && setProblem((isApiError(error) && error.code) || 'failed')
    )
    return () => {
      stopped = true
    }
  }, [name, login, setProblem])

  useEffect(() => {
    if (!ready) return
    let stopped = false
    skillShare.suggest(name, language).then(
      found => {
        if (stopped) return
        setCard(current => current && withSuggestion(current, found, language))
        setNotes(found.notes ?? [])
        setSuggestion('done')
      },
      () => !stopped && setSuggestion('failed')
    )
    return () => {
      stopped = true
    }
  }, [name, language, ready])

  const send = () =>
    run(async () => {
      if (!card) return
      try {
        setFiled(await skillShare.send(name, cardToSend(card, language)))
      } catch (error) {
        // The skill may have changed since it was read.
        if (isApiError(error) && error.code.startsWith('skill_')) {
          setReview(await skillShare.review(name))
        }
        throw error
      }
    })

  const footer = filed ? (
    <Button onClick={close}>{t('feedback.done')}</Button>
  ) : byAgent ? (
    connection?.available && (
      <Button variant="ghost" className="mr-auto" onClick={() => setByAgent(false)}>
        {t('Back')}
      </Button>
    )
  ) : (
    <>
      <Button variant="ghost" disabled={busy} onClick={close}>
        {t('Cancel')}
      </Button>
      {connected
        ? ready &&
          card && (
            <Button
              loading={busy}
              disabled={!agreed || !cardIsComplete(card)}
              onClick={() => void send()}
            >
              {t('eduhub.share.send')}
            </Button>
          )
        : connection?.state === 'disconnected' &&
          (ready || blocked === 'skill_not_yours') && (
            <Button loading={busy} onClick={() => void connect()}>
              {t('feedback.connect')}
            </Button>
          )}
    </>
  )

  const form = ready && card && (
    <>
      {suggestion !== 'done' && (
        <p role="status" className="flex items-center gap-2 text-[13px] text-muted-foreground">
          {suggestion === 'writing' && (
            <Loader2 aria-hidden className="h-3.5 w-3.5 shrink-0 animate-spin" />
          )}
          {t(suggestion === 'writing' ? 'eduhub.share.writing' : 'eduhub.share.writeYourself')}
        </p>
      )}
      <SkillCardFields
        card={card}
        change={patch => setCard(current => current && { ...current, ...patch })}
        language={language}
      />
      <FileList label={t('eduhub.share.files')} files={review.files} />
      {review.left_out.length > 0 && (
        <FileList label={t('eduhub.share.leftOut')} files={review.left_out} />
      )}
      {notes.length > 0 && (
        <InlineAlert tone="warning" role="note" title={t('eduhub.share.notes')}>
          <ul className="list-disc pl-4">
            {notes.map(note => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </InlineAlert>
      )}
      {connected ? (
        <>
          <label className="flex cursor-pointer items-start gap-2.5 text-sm leading-5">
            <input
              type="checkbox"
              className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--primary)]"
              checked={agreed}
              onChange={event => setAgreed(event.target.checked)}
            />
            {t('eduhub.share.agree')}
          </label>
          <p className="flex flex-wrap items-center gap-x-2 text-[13px] text-muted-foreground">
            {login ? t('feedback.postingAs', { login }) : t('feedback.connected')}
            <button
              type="button"
              disabled={busy}
              className="underline underline-offset-4 hover:text-foreground"
              onClick={() => void disconnect()}
            >
              {t('feedback.disconnect')}
            </button>
          </p>
        </>
      ) : (
        <p className="text-[13px] leading-5 text-muted-foreground">{t('feedback.connectHint')}</p>
      )}
    </>
  )

  return createPortal(
    <Dialog
      open
      size="md"
      title={t(filed ? 'eduhub.share.sentTitle' : 'eduhub.share.title')}
      description={
        filed
          ? undefined
          : t(byAgent ? 'eduhub.hint' : waiting ? 'feedback.connectHint' : 'eduhub.share.hint')
      }
      busy={busy}
      closeOnBackdrop={false}
      onClose={close}
      closeLabel={t('Close')}
      footer={footer}
    >
      <div className="grid gap-4">
        {filed ? (
          <p className="text-sm leading-6">
            {t('eduhub.share.sent')}{' '}
            <a href={filed.url} target="_blank" rel="noopener noreferrer" className={externalLink}>
              {t('feedback.viewIssue', { number: filed.number })}
              <ArrowUpRight aria-hidden className="h-3.5 w-3.5" />
            </a>
          </p>
        ) : byAgent ? (
          <AgentSteps kind="skill" name={name} />
        ) : waiting ? (
          <GitHubApproval connection={connection} copyFailed={() => setProblem('copy')} />
        ) : (
          <>
            {!review && !problem && (
              <Loader2
                role="status"
                aria-label={t('Loading...')}
                className="mx-auto my-6 h-5 w-5 animate-spin text-muted-foreground"
              />
            )}
            {blocked && (
              <InlineAlert tone="warning">
                {t(skillShareProblem(blocked))}
                {review && (blocked === 'skill_keys' || blocked === 'skill_not_yours') && (
                  <ul className="mt-1 list-disc break-all pl-4">
                    {(blocked === 'skill_keys' ? review.keys : [review.origin]).map(place => (
                      <li key={place}>{place}</li>
                    ))}
                  </ul>
                )}
              </InlineAlert>
            )}
            {form}
            {blocked !== 'skill_not_yours' && (
              <button
                type="button"
                className="justify-self-start text-[13px] text-muted-foreground underline underline-offset-4 hover:text-foreground"
                onClick={() => setByAgent(true)}
              >
                {t('eduhub.share.useAgent')}
              </button>
            )}
          </>
        )}
        {problem && problem !== blocked && !byAgent && (
          <InlineAlert tone="danger">
            {t(skillShareProblem(problem))}
            {problem === 'github_unconfirmed' && (
              <>
                {' '}
                <a
                  href={MY_ISSUES_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={externalLink}
                >
                  {t('feedback.myIssues')}
                </a>
              </>
            )}
          </InlineAlert>
        )}
      </div>
    </Dialog>,
    document.body
  )
}
