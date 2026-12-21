import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { RevisionChange, WritingSubmission } from './api'
import type { RequestFeedback } from './SubmissionFeedback'
import { WritingPicker } from './WritingPicker'
import { WritingRevision } from './WritingRevision'
export function WritingHistory({ id, submissions, requestComparison, requestFeedback }: {
  id: string
  submissions: WritingSubmission[]
  requestComparison: (id: string) => Promise<RevisionChange[]>
  requestFeedback: RequestFeedback
}) {
  const { t, i18n } = useTranslation()
  const [versionId, setVersionId] = useState<string>()
  const versionIndex = Math.max(0, submissions.findIndex(item => item.id === versionId))
  const version = submissions[versionIndex]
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
                label: t('languageWriting.revision', { number: item.revision_no }),
                detail: formatDate.format(new Date(item.submitted_at)),
              }))} />
          </div>
          <WritingRevision key={version.id} item={version} previous={submissions[versionIndex + 1]}
            requestComparison={requestComparison} requestFeedback={requestFeedback} />
        </div>
      ) : <p className="text-sm text-muted-foreground">{t('languageWriting.noVersionHistory')}</p>}
    </section>
  )
}
