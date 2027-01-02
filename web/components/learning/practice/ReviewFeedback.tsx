import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { getPracticeFeedback, type PracticeFeedback } from '@/lib/practice-api'

export function ReviewFeedback({
  id,
  version,
  answer,
  workspaceId,
}: {
  id: number
  version: number
  answer: string
  workspaceId?: string
}) {
  const { t } = useTranslation()
  const request = useRef<AbortController | null>(null)
  const [result, setResult] = useState<PracticeFeedback | 'pending' | 'failed' | null>(null)
  useEffect(() => () => request.current?.abort(), [])

  async function ask() {
    if (request.current) return
    const controller = new AbortController()
    request.current = controller
    setResult('pending')
    try {
      const reply = await getPracticeFeedback(id, version, answer, workspaceId, controller.signal)
      if (!controller.signal.aborted) setResult(reply)
    } catch {
      if (!controller.signal.aborted) setResult('failed')
    } finally {
      request.current = null
    }
  }

  return (
    <section aria-live="polite" className="space-y-2 rounded-xl border border-border p-4 text-sm">
      {result && typeof result === 'object' ? (
        <>
          <h3 className="font-medium">
            {result.result === 'correct'
              ? t('Correct')
              : result.result === 'partial'
                ? t('Partially correct')
                : t('Needs another try')}
          </h3>
          <p className="whitespace-pre-wrap break-words">{result.feedback}</p>
          {result.missing && <p className="break-words">{result.missing}</p>}
        </>
      ) : (
        <>
          <p className="text-muted-foreground">
            {t(
              'Send this question, reference and your answer to your AI tutor. Only your rating saves a review.'
            )}
          </p>
          {result === 'failed' && (
            <p role="status">{t('Feedback unavailable. You can still rate your recall.')}</p>
          )}
          <button
            type="button"
            className="font-medium text-primary hover:underline disabled:opacity-60"
            disabled={result === 'pending'}
            onClick={() => void ask()}
          >
            {result === 'pending' ? t('Checking…') : t('Ask for feedback')}
          </button>
        </>
      )}
    </section>
  )
}
