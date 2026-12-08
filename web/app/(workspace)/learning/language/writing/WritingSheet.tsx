import type { Ref } from 'react'
import { Bookmark, History, PenLine } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaSubmission, SchemaTask } from '@/contracts/generated/api'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { type RequestFeedback, SubmissionFeedback } from './SubmissionFeedback'
import styles from './writing-sheet.module.css'

export function WritingSheet({
  task, draft, submissions, busy, dirty, editorRef, onChange, onSave, onSubmit, onReload, requestFeedback,
}: {
  task: SchemaTask
  draft: string
  submissions: SchemaSubmission[]
  busy: boolean
  dirty: boolean
  editorRef: Ref<HTMLTextAreaElement>
  onChange: (text: string) => void
  onSave: () => void
  onSubmit: () => void
  onReload: () => void
  requestFeedback: RequestFeedback
}) {
  const { t, i18n } = useTranslation()
  const submittedAt = new Intl.DateTimeFormat(i18n.resolvedLanguage, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })

  return (
    <section aria-labelledby="writing-sheet-title" className="min-w-0">
      <div className={styles.sheet}>
        <header className={styles.header}>
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <PenLine size={15} aria-hidden />
            <span dir="auto">{task.target_language}</span>
            {task.level && <span>{task.level}</span>}
          </div>
          <h2 id="writing-sheet-title" dir="auto" className="mt-3 break-words font-serif text-3xl leading-tight sm:text-4xl">
            {task.title}
          </h2>
          <p dir="auto" className="mt-3 whitespace-pre-wrap break-words text-sm leading-relaxed text-muted-foreground">
            {task.instructions}
          </p>
          {task.material_snapshot && (
            <details className="mt-4 rounded-lg border border-border bg-background/40 px-3 py-2 text-sm">
              <summary className="cursor-pointer break-words font-medium">
                {t('languageWriting.material')} · {task.material_snapshot.title}
              </summary>
              <p dir="auto" className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap break-words leading-relaxed">
                {task.material_snapshot.text}
              </p>
            </details>
          )}
        </header>
        <label className="block">
          <span className="sr-only">{t('languageWriting.draft')}</span>
          <textarea
            ref={editorRef}
            dir="auto"
            className={styles.editor}
            rows={12}
            maxLength={20000}
            value={draft}
            readOnly={busy}
            onChange={event => onChange(event.target.value)}
          />
        </label>
        <footer className="flex flex-wrap items-center gap-2 border-t border-border px-4 py-4 sm:px-8">
          <button type="button" className={pageActionClass('secondary')} disabled={busy || !dirty} onClick={onSave}>
            <Bookmark size={14} aria-hidden /> {t('languageWriting.saveDraft')}
          </button>
          <button type="button" className={pageActionClass()} disabled={busy || !draft.trim()} onClick={onSubmit}>
            {t('languageWriting.submit')}
          </button>
          {dirty && (
            <button type="button" className={pageActionClass('secondary')} disabled={busy} onClick={onReload}>
              {t('languageWriting.reloadDraft')}
            </button>
          )}
        </footer>
      </div>
      {submissions.length > 0 && (
        <section className="mt-5 grid gap-3 rounded-xl border border-border bg-card p-4">
          <h3 className="flex items-center gap-2 font-medium">
            <History size={16} aria-hidden /> {t('languageWriting.history')}
          </h3>
          {submissions.map((item, index) => (
            <details key={item.id} open={index === 0} className="border-t border-border pt-2">
              <summary className="cursor-pointer text-sm">
                <span className="inline-flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <span>{t('languageWriting.revision', { number: item.revision_no })}</span>
                  <time dateTime={item.submitted_at} className="text-xs tabular-nums text-muted-foreground">
                    {submittedAt.format(new Date(item.submitted_at))}
                  </time>
                </span>
              </summary>
              <SubmissionFeedback submission={item} requestFeedback={requestFeedback} />
            </details>
          ))}
        </section>
      )}
    </section>
  )
}
