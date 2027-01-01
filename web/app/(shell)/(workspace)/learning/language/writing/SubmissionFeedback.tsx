'use client'

import { Fragment, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { ScanText, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaSubmission, SchemaWritingFeedback } from '@/contracts/generated/api'
import { Button } from '@/shared/ui/Button'
import { isApiError } from '@/shared/api/errors'
import styles from './writing-sheet.module.css'
import { useIssuePopover } from './useIssuePopover'

export type RequestFeedback = (submissionId: string, refresh: boolean) => Promise<SchemaWritingFeedback>

export function SubmissionFeedback({ submission, requestFeedback, showText, visible, onStartReview, renderToolbar }: {
  submission: SchemaSubmission
  requestFeedback: RequestFeedback
  showText: boolean
  visible: boolean
  onStartReview: () => void
  renderToolbar: (proofreadButton: ReactNode) => ReactNode
}) {
  const { t } = useTranslation()
  const [generated, setGenerated] = useState<SchemaWritingFeedback>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const popover = useIssuePopover<number>(showText && visible && !pending)
  const feedback = generated ?? submission.feedback
  const text = submission.text.trimEnd()
  const annotations = feedback?.annotations.filter(annotation => annotation.end <= text.length) ?? []
  const active = popover.active === undefined ? undefined : annotations[popover.active]
  const detailId = `writing-annotation-${submission.id}`
  const kindLabel = (kind: 'spelling' | 'grammar') =>
    kind === 'spelling' ? t('languageWriting.spelling') : t('languageWriting.grammar')

  async function generate() {
    onStartReview()
    setPending(true)
    setError('')
    try {
      setGenerated(await requestFeedback(submission.id, Boolean(feedback)))
      popover.close()
    } catch (err) {
      setError(isApiError(err) && err.status === 503
        ? 'languageWriting.feedbackNeedsModel'
        : 'languageWriting.feedbackError')
    } finally {
      setPending(false)
    }
  }

  return (
    <>
      {renderToolbar(
        <Button size="sm" variant="secondary" className="min-h-9" disabled={pending}
          icon={<ScanText size={15} aria-hidden />} onClick={() => void generate()}>
          {pending
            ? t('languageWriting.checkingDraft')
            : feedback ? t('languageWriting.refreshFeedback') : t('languageWriting.getFeedback')}
        </Button>
      )}
      <div hidden={!showText} className={`w-full min-w-0 ${showText ? 'mt-3 grid gap-3' : ''}`}>
        <p dir="auto" className={styles.historyText}>
          {annotations.map((annotation, index) => (
            <Fragment key={annotation.start}>
              {text.slice(annotations[index - 1]?.end ?? 0, annotation.start)}
              <span
                role="button"
                tabIndex={0}
                aria-label={`${kindLabel(annotation.kind)}: ${annotation.quote}`}
                data-history-annotation
                aria-expanded={popover.active === index}
                aria-controls={popover.active === index ? detailId : undefined}
                onMouseEnter={event => popover.open(index, event.currentTarget, event)}
                onMouseMove={event => popover.move(index, event.currentTarget, event)}
                onMouseLeave={popover.scheduleClose}
                onFocus={event => popover.open(index, event.currentTarget)}
                onBlur={popover.scheduleClose}
                onClick={event => popover.open(index, event.currentTarget, event)}
                onKeyDown={event => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    popover.open(index, event.currentTarget)
                  }
                }}
                className={`inline cursor-help whitespace-pre-wrap bg-transparent
                  focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring
                  ${annotation.kind === 'spelling'
                    ? styles.spellingCircle
                    : styles.grammarMark}`}
              >
                {text.slice(annotation.start, annotation.end)}
              </span>
            </Fragment>
          ))}
          {text.slice(annotations.at(-1)?.end ?? 0)}
        </p>
        {active && showText && visible && createPortal(
          <div id={detailId} ref={popover.ref} role="dialog" aria-label={t('languageWriting.issueDetail')}
            className={`${styles.issuePopover} ${styles.writingPalette}`}
            style={popover.style}
            onMouseEnter={popover.cancelClose} onMouseLeave={popover.scheduleClose} onFocus={popover.cancelClose}>
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm font-semibold">{kindLabel(active.kind)}</p>
                <button type="button" className="rounded p-1 hover:bg-muted focus-visible:outline-ring"
                  aria-label={t('Close')} onClick={popover.close}><X size={15} aria-hidden /></button>
              </div>
              <p className="mt-1 whitespace-pre-wrap break-words" dir="auto">
                <del className="text-muted-foreground">{active.quote}</del>
                {active.replacement && <> <span aria-hidden>→</span> <ins>{active.replacement}</ins></>}
              </p>
              <p className="mt-1.5 break-words text-muted-foreground" dir="auto">{active.explanation}</p>
          </div>, document.body,
        )}
        {feedback && annotations.length === 0 && (
          <p className="text-sm text-muted-foreground">{t('languageWriting.noAnnotations')}</p>
        )}
        {error && <p role="alert" className="text-sm text-destructive">{t(error)}</p>}
      </div>
    </>
  )
}
