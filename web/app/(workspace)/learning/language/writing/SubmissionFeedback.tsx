'use client'

import { Fragment, useState, type ReactNode } from 'react'
import { ScanText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaSubmission, SchemaWritingFeedback } from '@/contracts/generated/api'
import { Button } from '@/shared/ui/Button'
import { isApiError } from '@/shared/api/errors'
import styles from './writing-sheet.module.css'

export type RequestFeedback = (submissionId: string, refresh: boolean) => Promise<SchemaWritingFeedback>

export function SubmissionFeedback({ submission, requestFeedback, showText, onStartReview, renderToolbar }: {
  submission: SchemaSubmission
  requestFeedback: RequestFeedback
  showText: boolean
  onStartReview: () => void
  renderToolbar: (proofreadButton: ReactNode) => ReactNode
}) {
  const { t } = useTranslation()
  const [generated, setGenerated] = useState<SchemaWritingFeedback>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<number>()
  const feedback = generated ?? submission.feedback
  const text = submission.text.trimEnd()
  const annotations = feedback?.annotations.filter(annotation => annotation.end <= text.length) ?? []
  const active = selected === undefined ? undefined : annotations[selected]
  const detailId = `writing-annotation-${submission.id}`
  const kindLabel = (kind: 'spelling' | 'grammar') =>
    kind === 'spelling' ? t('languageWriting.spelling') : t('languageWriting.grammar')

  async function generate() {
    onStartReview()
    setPending(true)
    setError('')
    try {
      setGenerated(await requestFeedback(submission.id, Boolean(feedback)))
      setSelected(undefined)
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
        {annotations.length > 0 && (
          <p className="text-xs text-muted-foreground">{t('languageWriting.annotationHelp')}</p>
        )}
        <p dir="auto" className={styles.historyText}>
          {annotations.map((annotation, index) => (
            <Fragment key={annotation.start}>
              {text.slice(annotations[index - 1]?.end ?? 0, annotation.start)}
              <button
                type="button"
                aria-label={`${kindLabel(annotation.kind)}: ${annotation.quote}`}
                aria-expanded={selected === index}
                aria-controls={detailId}
                onClick={() => setSelected(current => current === index ? undefined : index)}
                className={`inline whitespace-pre-wrap
                  hover:bg-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring aria-expanded:bg-muted
                  ${annotation.kind === 'spelling'
                    ? styles.spellingCircle
                    : 'rounded-sm underline decoration-wavy decoration-primary underline-offset-4'}`}
              >
                {text.slice(annotation.start, annotation.end)}
              </button>
            </Fragment>
          ))}
          {text.slice(annotations.at(-1)?.end ?? 0)}
        </p>
        <div id={detailId} hidden={!active}
          className="rounded-lg border border-border bg-muted/40 px-3 py-2.5 text-sm">
          {active && (
            <>
              <p className="font-medium">{kindLabel(active.kind)}</p>
              <p className="mt-1 whitespace-pre-wrap break-words" dir="auto">
                <del className="text-muted-foreground">{active.quote}</del>
                {active.replacement && <> <span aria-hidden>→</span> <ins>{active.replacement}</ins></>}
              </p>
              <p className="mt-1.5 break-words text-muted-foreground" dir="auto">{active.explanation}</p>
            </>
          )}
        </div>
        {feedback && annotations.length === 0 && (
          <p className="text-sm text-muted-foreground">{t('languageWriting.noAnnotations')}</p>
        )}
        {error && <p role="alert" className="text-sm text-destructive">{t(error)}</p>}
      </div>
    </>
  )
}
