import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { SubmissionFeedback, type RequestFeedback } from './SubmissionFeedback'
import type { RevisionChange, WritingSubmission } from './api'

import styles from './writing-sheet.module.css'

const removedStyle = 'bg-transparent line-through decoration-destructive'
const addedStyle = 'bg-transparent underline decoration-primary underline-offset-4'

export function WritingRevision({ item, previous, requestComparison, requestFeedback }: {
  item: WritingSubmission
  previous?: WritingSubmission
  requestComparison: (id: string) => Promise<RevisionChange[]>
  requestFeedback: RequestFeedback
}) {
  const { t } = useTranslation()
  const [full, setFull] = useState(true)
  const [changes, setChanges] = useState<RevisionChange[]>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (full || changes || failed) return
    let active = true
    requestComparison(item.id).then(result => {
      if (active) setChanges(result)
    }, () => {
      if (active) setFailed(true)
    })
    return () => { active = false }
  }, [full, changes, failed, item.id, requestComparison])

  return (
    <>
      {item.note && <p className="mt-2 whitespace-pre-wrap break-words text-sm text-muted-foreground" dir="auto">{item.note}</p>}
      {previous && (
        <div className="mt-2 flex flex-wrap gap-1.5" role="group" aria-label={t('languageWriting.revisionView')}>
          <Button size="sm" variant="secondary" aria-pressed={!full}
            className="aria-pressed:border-primary/30 aria-pressed:bg-primary/10 aria-pressed:text-primary"
            title={t('languageWriting.comparePrevious')} onClick={() => setFull(current => !current)}>
            {t('languageWriting.compareToggle')}
          </Button>
        </div>
      )}
      <div hidden={!full}>
        <SubmissionFeedback submission={item} requestFeedback={requestFeedback} />
      </div>
      {!full && (failed ? (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
          <p role="alert">{t('languageWriting.comparisonError')}</p>
          <Button size="sm" variant="secondary" onClick={() => setFailed(false)}>{t('languageWriting.retry')}</Button>
        </div>
      ) : changes ? (
        <div className="mt-3">
          {changes.some(change => change.kind !== 'equal') ? (
            <>
              <p className="mb-2 flex gap-3 text-xs text-muted-foreground">
                <del className={removedStyle}>{t('languageWriting.revisionRemoved')}</del>
                <ins className={addedStyle}>{t('languageWriting.revisionAdded')}</ins>
              </p>
              <p dir="auto" className={styles.historyText}>
                {changes.map((change, index) => change.kind === 'equal' ? change.text : change.kind === 'removed'
                  ? <del key={index} className={removedStyle}>{change.text}</del>
                  : <ins key={index} className={addedStyle}>{change.text}</ins>)}
              </p>
            </>
          ) : <p className="text-sm text-muted-foreground">{t('languageWriting.comparisonIdentical')}</p>}
        </div>
      ) : <p className="mt-2 text-sm text-muted-foreground" role="status">{t('languageWriting.loading')}</p>)}
    </>
  )
}
