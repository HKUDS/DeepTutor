import { useTranslation } from 'react-i18next'
import type { WritingGuidance } from './api'
import { EvaluationStrengths } from './EvaluationStrengths'

export function VersionEvaluation({ evaluation }: { evaluation?: WritingGuidance }) {
  const { t, i18n } = useTranslation()
  if (!evaluation) return null
  const formatDate = new Intl.DateTimeFormat(i18n.resolvedLanguage, {
    dateStyle: 'medium', timeStyle: 'short',
  })

  return (
    <section aria-label={t('languageWriting.evaluationTitle')} className="mt-6 w-full border-t border-border pt-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold">{t('languageWriting.evaluationTitle')}</h3>
        <time dateTime={evaluation.created_at} className="text-xs text-muted-foreground">
          {formatDate.format(new Date(evaluation.created_at))}
        </time>
      </div>
      <div className="mt-2 min-w-0 break-words">
        <EvaluationStrengths evaluation={evaluation} />
        {!!evaluation.suggestions?.length && (
          <div className="mt-3 space-y-2">
            <h4 className="text-sm font-semibold">{t('languageWriting.evaluationSuggestions')}</h4>
            {evaluation.suggestions.map((suggestion, index) => (
              <div key={index} className="rounded-lg border border-border bg-card p-3">
                <p className="text-sm leading-relaxed" dir="auto">{suggestion.advice}</p>
                {suggestion.quote && <blockquote className="mt-2 whitespace-pre-wrap border-s-2 border-primary/40 ps-2 text-xs text-muted-foreground" dir="auto">{suggestion.quote}</blockquote>}
                {suggestion.addressed && <p className="mt-2 text-xs text-muted-foreground">{t('languageWriting.suggestionAddressed')}</p>}
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}
