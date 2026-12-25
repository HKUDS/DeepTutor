import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { RevisionChange, WritingGuidance, WritingSubmission } from './api'
import type { RequestFeedback } from './SubmissionFeedback'
import { WritingPicker } from '../WritingPicker'
import { WritingRevision } from './WritingRevision'
import { latestVersionEvaluation } from './writing-evaluations'
export function WritingHistory({ id, submissions, requestComparison, requestFeedback, evaluationHistory = [], visible = true }: {
  id: string
  submissions: WritingSubmission[]
  requestComparison: (id: string) => Promise<RevisionChange[]>
  requestFeedback: RequestFeedback
  evaluationHistory?: WritingGuidance[]
  visible?: boolean
}) {
  const { t, i18n } = useTranslation()
  const [versionId, setVersionId] = useState<string>()
  const versionIndex = Math.max(0, submissions.findIndex(item => item.id === versionId))
  const version = submissions[versionIndex]
  const evaluation = version && latestVersionEvaluation(evaluationHistory, version.attempt_id, version.draft_version, version.text)
  const formatDate = new Intl.DateTimeFormat(i18n.resolvedLanguage, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })

  return (
    <section id={id} aria-label={t('languageWriting.history')} tabIndex={-1}
      className="min-h-[clamp(32rem,65vh,48rem)] scroll-mt-[calc(var(--writing-toolbar-height,4rem)+0.75rem)] px-[var(--paper-inset)] py-5 focus:outline-none">
      {version ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <div className="min-w-0 max-w-80 flex-1 basis-40">
            <WritingPicker value={version.id} onChange={setVersionId}
              ariaLabel={t('languageWriting.history')} placeholder={t('languageWriting.none')}
              items={submissions.map(item => ({
                value: item.id,
                label: [
                  t('languageWriting.revision', { number: item.revision_no }),
                  item.note?.trim(),
                ].filter(Boolean).join(' · '),
                detail: formatDate.format(new Date(item.submitted_at)),
              }))} />
          </div>
          <WritingRevision key={version.id} item={version} previous={submissions[versionIndex + 1]}
            requestComparison={requestComparison} requestFeedback={requestFeedback} visible={visible}
            evaluation={evaluation} />
        </div>
      ) : <p className="text-sm text-muted-foreground">{t('languageWriting.noVersionHistory')}</p>}
    </section>
  )
}
