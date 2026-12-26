'use client'

import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { useCardSubmission, type SubmitUserReply } from '@/hooks/use-card-submission'
import { REPLY_NOT_DELIVERED } from '@/lib/ask-user-state'

export default function CalendarPlanCard({
  question,
  rows,
  onSubmit,
}: {
  question: { id: string; prompt: string; options: { label: string }[] }
  rows: string[]
  onSubmit: SubmitUserReply
}) {
  const { t } = useTranslation()
  const { sending, failed, failureMessage, submit } = useCardSubmission(onSubmit)
  return (
    <section
      className="mt-3 space-y-3 rounded-xl border border-[var(--border)] bg-[var(--card)] p-3.5"
      aria-busy={sending}
    >
      <p className="text-sm font-medium">{question.prompt}</p>
      <details className="text-sm">
        <summary className="cursor-pointer">{t('Preview')}</summary>
        <ol className="mt-1 max-h-64 list-decimal space-y-1 overflow-y-auto break-words pl-6">
          {rows.map((row, index) => (
            <li key={index}>{row}</li>
          ))}
        </ol>
      </details>
      <div className="flex flex-wrap gap-2">
        {question.options.map(({ label }, index) => (
          <Button
            key={label}
            size="sm"
            variant={index === 0 ? 'primary' : 'secondary'}
            disabled={sending}
            onClick={() =>
              void submit({ text: label, answers: [{ questionId: question.id, text: label }] })
            }
          >
            {label}
          </Button>
        ))}
      </div>
      {failed && (
        <p role="alert" className="text-sm text-[var(--destructive)]">
          {t(failureMessage ?? REPLY_NOT_DELIVERED)}
        </p>
      )}
    </section>
  )
}
