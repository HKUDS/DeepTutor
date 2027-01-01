import { Locate } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import MarkdownRenderer from '@/components/common/MarkdownRenderer'
import { Button } from '@/shared/ui/Button'
import type { WritingGuidance } from './api'
import { locateEvaluationQuote, type WritingRange } from './writing-ranges'

export function EvaluationStrengths({ evaluation, draft, onLocate }: {
  evaluation: WritingGuidance
  draft?: string
  onLocate?: (range: WritingRange) => void
}) {
  const { t } = useTranslation()
  const strengths = evaluation.strengths ?? []
  return (
    <>
      {(strengths.length > 0 || !!evaluation.suggestions?.length) && (
        <h4 className="text-sm font-semibold">{t('languageWriting.evaluationStrengths')}</h4>
      )}
      {evaluation.message && <MarkdownRenderer content={evaluation.message} variant="compact" />}
      {strengths.length > 0 && (
        <div className="mt-3 space-y-4">
          {strengths.map((strength, index) => {
            const location = draft === undefined ? undefined : locateEvaluationQuote(evaluation.draft_text, draft, strength.quote)
            return (
              <section key={index} className="min-w-0">
                <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                  <h5 className="text-sm font-semibold" dir="auto">{strength.label}</h5>
                  {onLocate && location && (
                    <Button size="sm" variant="ghost" className="text-muted-foreground" icon={<Locate size={14} aria-hidden />}
                      onClick={() => onLocate(location)}>{t('languageCoach.locatePassage')}</Button>
                  )}
                </div>
                <blockquote className="mt-1 whitespace-pre-wrap break-words border-s-2 border-primary/40 ps-2 text-sm font-medium" dir="auto">{strength.quote}</blockquote>
                <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground" dir="auto">{strength.explanation}</p>
                {onLocate && !location && (
                  <p className="mt-2 text-xs text-muted-foreground">{t('languageWriting.evaluationQuoteUnavailable')}</p>
                )}
              </section>
            )
          })}
        </div>
      )}
    </>
  )
}
