'use client'

import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaSubmission, SchemaWritingFeedback } from '@/contracts/generated/api'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { isApiError } from '@/shared/api/errors'

export type RequestFeedback = (submissionId: string, refresh: boolean) => Promise<SchemaWritingFeedback>

export function SubmissionFeedback({ submission, requestFeedback }: {
  submission: SchemaSubmission
  requestFeedback: RequestFeedback
}) {
  const { t } = useTranslation()
  const [generated, setGenerated] = useState<SchemaWritingFeedback>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<number>()
  const feedback = generated ?? submission.feedback
  const { text } = submission
  const annotations = feedback?.annotations ?? []
  const active = selected === undefined ? undefined : annotations[selected]
  const detailId = `writing-annotation-${submission.id}`
  const kindLabel = (kind: 'spelling' | 'grammar') =>
    kind === 'spelling' ? t('languageWriting.spelling') : t('languageWriting.grammar')

  async function generate() {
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
    <div className="mt-3 grid gap-3">
      {annotations.length > 0 && (
        <p className="text-xs text-muted-foreground">{t('languageWriting.annotationHelp')}</p>
      )}
      <p dir="auto" className="whitespace-pre-wrap break-words">
        {annotations.map((annotation, index) => (
          <Fragment key={annotation.start}>
            {text.slice(annotations[index - 1]?.end ?? 0, annotation.start)}
            <button
              type="button"
              aria-label={`${kindLabel(annotation.kind)}: ${annotation.quote}`}
              aria-expanded={selected === index}
              aria-controls={detailId}
              onClick={() => setSelected(current => current === index ? undefined : index)}
              className={`inline whitespace-pre-wrap rounded-sm underline decoration-wavy underline-offset-4
                hover:bg-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring aria-expanded:bg-muted
                ${annotation.kind === 'spelling' ? 'decoration-destructive' : 'decoration-primary'}`}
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
      <div>
        <button type="button" className={pageActionClass('secondary')} disabled={pending}
          onClick={() => void generate()}>
          {pending
            ? t('Generating…')
            : feedback ? t('languageWriting.refreshFeedback') : t('languageWriting.getFeedback')}
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-destructive">{t(error)}</p>}
    </div>
  )
}
