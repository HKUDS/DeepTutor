'use client'

import Link from 'next/link'
import { useEffect, useRef } from 'react'
import { RefreshCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { BookApiError } from '@/lib/book-api'
import { bookErrorMessage, KNOWN_BOOK_ERROR_CODES } from '@/lib/book-errors'
import { describeBookRequestFailure } from '@/lib/book-failure'
import { BookSocketOutcomeUnknownError } from '@/lib/book-ws-operation'
import { Button } from '@/shared/ui/Button'
import { InlineAlert } from '@/shared/ui/InlineAlert'

/**
 * A failed step of the new-book flow: what happened, what to do, and the
 * original error one click away.
 *
 * Sticks to the top of the scroller, because the form is taller than most
 * windows and the button that failed sits at its far end.
 */
export default function BookRequestAlert({
  title,
  error,
  onRetry,
  retrying,
  onCheckBooks,
}: {
  title: string
  error: unknown
  onRetry: () => void
  retrying: boolean
  /**
   * Opens the library. With it, a request that got no answer is reported as
   * just that, and looking for its book comes before sending it again.
   */
  onCheckBooks?: () => void
}) {
  const { t } = useTranslation()
  const ref = useRef<HTMLDivElement>(null)
  const known =
    error instanceof BookApiError && !!error.code && KNOWN_BOOK_ERROR_CODES.includes(error.code)
  const failure = describeBookRequestFailure(error)
  const unknown = !!onCheckBooks && error instanceof BookSocketOutcomeUnknownError
  const detail = [
    error instanceof BookApiError
      ? [error.status, error.code].filter(Boolean).join(' ')
      : '',
    error instanceof Error ? error.message : String(error),
  ]
    .filter(Boolean)
    .join('\n')

  // Submitting disables the button that had focus, which drops focus on the
  // page. Put it on the alert, unless the reader has moved on to a field.
  useEffect(() => {
    if (!document.activeElement || document.activeElement === document.body)
      ref.current?.focus({ preventScroll: true })
  }, [error])

  return (
    <div
      ref={ref}
      tabIndex={-1}
      className="sticky top-2 z-20 mb-5 rounded-xl bg-[var(--background)] shadow-sm outline-none"
    >
      <InlineAlert
        role="alert"
        tone={unknown ? 'warning' : 'danger'}
        title={unknown ? t('It is not clear whether your proposal was generated') : title}
      >
        <p>
          {unknown
            ? t('The connection was lost or timed out, so the proposal may still be generating. Check the books in this workspace first: sending it again could create a second one.')
            : known
              ? bookErrorMessage(error, t)
              : t(failure.message)}{' '}
          {t('What you entered is still here.')}
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2">
          {unknown && (
            <Button size="sm" onClick={onCheckBooks}>
              {t('Check books')}
            </Button>
          )}
          <Button
            size="sm"
            variant="secondary"
            onClick={onRetry}
            loading={retrying}
            icon={<RefreshCcw aria-hidden className="h-3.5 w-3.5" />}
          >
            {unknown ? t('Send again anyway') : t('Try again')}
          </Button>
          {!unknown && !known && failure.checkModel && (
            <Link href="/settings/llm" className="text-xs font-medium underline underline-offset-2">
              {t('Open model settings')}
            </Link>
          )}
        </div>
        <details className="mt-2 text-xs">
          <summary className="w-fit cursor-pointer">{t('Technical details')}</summary>
          <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px]">
            {detail}
          </pre>
        </details>
      </InlineAlert>
    </div>
  )
}
