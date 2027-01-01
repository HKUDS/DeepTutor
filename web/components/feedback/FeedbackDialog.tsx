'use client'

import { useCallback, useId, useState } from 'react'
import { createPortal } from 'react-dom'
import { usePathname } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { ArrowUpRight, BookOpen, Bug, CircleHelp, Lightbulb, type LucideIcon } from 'lucide-react'
import { externalLink, GitHubApproval } from '@/components/feedback/GitHubApproval'
import { useGitHubConnection } from '@/components/feedback/useGitHubConnection'
import { inputClass } from '@/components/settings/shared'
import { useAppShell } from '@/context/AppShellContext'
import { copyText } from '@/lib/clipboard'
import {
  FEEDBACK_KINDS,
  feedbackGitHub,
  feedbackPage,
  feedbackProblem,
  fileFeedback,
  MY_ISSUES_URL,
  previewFeedback,
  readFeedbackDraft,
  saveFeedbackDraft,
  type FeedbackKind,
  type FeedbackPreview,
  type FiledIssue,
} from '@/lib/feedback-api'
import { Button } from '@/shared/ui/Button'
import { Dialog } from '@/shared/ui/Dialog'
import { Field } from '@/shared/ui/Field'
import { InlineAlert } from '@/shared/ui/InlineAlert'

const ICONS: Record<FeedbackKind, LucideIcon> = {
  bug: Bug,
  idea: Lightbulb,
  question: CircleHelp,
  docs: BookOpen,
}
/** The last line only tells the repository which labels to add. */
const readable = (body: string) => body.replace(/\s*<!-- deeptutor-feedback [^>]*-->\s*$/, '')

/**
 * Write feedback, read exactly what becomes public, and file it as a GitHub
 * issue under the reader's own name. Where signing in is not possible the same
 * text opens as a filled-in form on github.com.
 */
export function FeedbackDialog({ close }: { close: () => void }) {
  const { t } = useTranslation()
  const { language } = useAppShell()
  const pathname = usePathname()
  const kindLabel = useId()
  const [draft, setDraft] = useState(readFeedbackDraft)
  const [title, setTitle] = useState('')
  const [preview, setPreview] = useState<FeedbackPreview | null>(null)
  const { connection, setConnection, busy, problem, setProblem, run, connect, disconnect } =
    useGitHubConnection()
  const [filed, setFiled] = useState<FiledIssue | null>(null)
  const [pasteNeeded, setPasteNeeded] = useState(false)

  const change = (patch: Partial<typeof draft>) => {
    const next = { ...draft, ...patch }
    setDraft(next)
    saveFeedbackDraft(next)
  }
  const report = useCallback(
    () => ({ ...draft, page: feedbackPage(pathname ?? ''), language }),
    [draft, language, pathname]
  )
  const review = () =>
    run(async () => {
      const [text, account] = await Promise.all([
        previewFeedback(report()),
        // Reading the connection is optional: the form on github.com needs none.
        feedbackGitHub.read().catch(() => null),
      ])
      setPreview(text)
      setTitle(text.title)
      setConnection(account)
    })
  const send = () =>
    run(async () => {
      setFiled(await fileFeedback({ ...report(), title }))
      saveFeedbackDraft(null)
    })

  const waiting = connection?.state === 'waiting'

  const openForm = () => {
    if (!preview || preview.web_url_filled) return
    setPasteNeeded(true)
    void copyText(readable(preview.body)).catch(() => setProblem('copy'))
  }
  const formLink = (label: string, className: string) => (
    <a
      href={preview?.web_url}
      target="_blank"
      rel="noopener noreferrer"
      className={className}
      onClick={openForm}
    >
      {label}
      <ArrowUpRight aria-hidden className="h-4 w-4" />
    </a>
  )

  const canSend = connection?.state === 'connected'
  const canConnect = connection?.available && connection.state === 'disconnected'

  // Approving is a step of its own: the text was just read, and the warning must stay in view.
  const description = waiting
    ? t('feedback.connectHint')
    : preview
      ? t('feedback.publicHint')
      : t('feedback.hint')

  const footer = filed ? (
    <Button onClick={close}>{t('feedback.done')}</Button>
  ) : preview ? (
    <>
      <Button
        variant="ghost"
        className="mr-auto"
        disabled={busy}
        onClick={() => {
          setPreview(null)
          setProblem('')
        }}
      >
        {t('Back')}
      </Button>
      {canSend ? (
        <Button loading={busy} disabled={!title.trim()} onClick={() => void send()}>
          {t('feedback.send')}
        </Button>
      ) : canConnect ? (
        <Button loading={busy} onClick={() => void connect()}>
          {t('feedback.connect')}
        </Button>
      ) : (
        !waiting &&
        formLink(
          t('feedback.openForm'),
          'inline-flex min-h-10 items-center gap-2 rounded-xl bg-primary px-4 text-sm font-medium text-primary-foreground shadow-sm hover:brightness-95'
        )
      )}
    </>
  ) : (
    <>
      <Button variant="ghost" onClick={close}>
        {t('Cancel')}
      </Button>
      <Button loading={busy} disabled={!draft.content.trim()} onClick={() => void review()}>
        {t('feedback.review')}
      </Button>
    </>
  )

  return createPortal(
    <Dialog
      open
      size="md"
      title={filed ? t('feedback.sentTitle') : t('profileMenu.feedback')}
      description={filed ? undefined : description}
      busy={busy}
      closeOnBackdrop={false}
      onClose={close}
      closeLabel={t('Close')}
      footer={footer}
    >
      <div className="grid gap-4">
        {filed ? (
          <p className="text-sm leading-6">
            {t('feedback.sent')}{' '}
            <a href={filed.url} target="_blank" rel="noopener noreferrer" className={externalLink}>
              {t('feedback.viewIssue', { number: filed.number })}
              <ArrowUpRight aria-hidden className="h-3.5 w-3.5" />
            </a>
          </p>
        ) : preview ? (
          <>
            {!waiting && (
              <>
                <Field label={t('Title')}>
                  <input
                    className={inputClass}
                    value={title}
                    maxLength={200}
                    onChange={event => setTitle(event.target.value)}
                  />
                </Field>
                <div className="grid gap-1.5">
                  <span className="text-sm font-medium">{t('feedback.content')}</span>
                  <pre
                    tabIndex={0}
                    aria-label={t('feedback.content')}
                    className="max-h-56 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-muted px-3 py-2.5 font-sans text-[13px] leading-5"
                  >
                    {readable(preview.body)}
                  </pre>
                </div>
              </>
            )}
            {waiting && (
              <GitHubApproval connection={connection} copyFailed={() => setProblem('copy')} />
            )}
            {canConnect && (
              <p className="text-[13px] leading-5 text-muted-foreground">
                {t('feedback.connectHint')}
              </p>
            )}
            {canSend && (
              <p className="flex flex-wrap items-center gap-x-2 text-[13px] text-muted-foreground">
                {connection.login
                  ? t('feedback.postingAs', { login: connection.login })
                  : t('feedback.connected')}
                <button
                  type="button"
                  disabled={busy}
                  className="underline underline-offset-4 hover:text-foreground"
                  onClick={() => void disconnect()}
                >
                  {t('feedback.disconnect')}
                </button>
              </p>
            )}
            {connection?.available && (
              <p className="text-[13px] text-muted-foreground">
                {formLink(t('feedback.openFormInstead'), externalLink)}
              </p>
            )}
            {pasteNeeded && <InlineAlert tone="info">{t('feedback.paste')}</InlineAlert>}
          </>
        ) : (
          <>
            <div className="grid gap-1.5">
              <span id={kindLabel} className="text-sm font-medium">
                {t('feedback.kind')}
              </span>
              <div
                role="radiogroup"
                aria-labelledby={kindLabel}
                className="grid gap-2 sm:grid-cols-2"
              >
                {FEEDBACK_KINDS.map(kind => {
                  const Icon = ICONS[kind]
                  return (
                    <label
                      key={kind}
                      className="flex cursor-pointer items-center gap-2.5 rounded-xl border border-border px-3 py-2.5 text-sm transition-colors hover:bg-muted has-[:checked]:border-primary has-[:checked]:bg-accent has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring"
                    >
                      <input
                        type="radio"
                        name={kindLabel}
                        className="sr-only"
                        checked={draft.kind === kind}
                        onChange={() => change({ kind })}
                      />
                      <Icon aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
                      {t(`feedback.kinds.${kind}`)}
                    </label>
                  )
                })}
              </div>
            </div>
            <Field label={t('feedback.content')} hint={t('feedback.keepPrivate')}>
              <textarea
                data-autofocus
                className={`${inputClass} min-h-36 resize-y`}
                value={draft.content}
                maxLength={20000}
                placeholder={t(`feedback.placeholders.${draft.kind}`)}
                onChange={event => change({ content: event.target.value })}
              />
            </Field>
          </>
        )}
        {problem && (
          <InlineAlert tone="danger">
            {t(feedbackProblem(problem))}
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
