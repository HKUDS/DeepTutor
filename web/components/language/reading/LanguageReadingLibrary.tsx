'use client'

import Link from 'next/link'
import { useEffect, useState } from 'react'
import { ArrowLeft, ArrowRight, Bookmark, BookOpen, FileText, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import {
  LearningErrorState,
  LearningShell,
  LearningSkeleton,
} from '@/components/learning/LearningShell'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { Button } from '@/shared/ui/Button'
import { Dialog } from '@/shared/ui/Dialog'
import { notifyReadingChanged, readingApi, type ReadingDocument } from '@/lib/language-reading-api'
import { readingStatus, resumeArticle } from './readingText'
import { LANGUAGE_HOME, languageReadingArticleRoute } from '@/lib/learning-routes'
import { ReadingImportPanel } from './ReadingImportPanel'
import styles from './reading.module.css'

const sourceLabels = {
  example: 'englishReading.example',
  upload: 'englishReading.uploadedFile',
  url: 'englishReading.webArticle',
  text: 'englishReading.pastedText',
  library: 'englishReading.libraryCopy',
} as const

export function LanguageReadingLibrary() {
  const { t, i18n } = useTranslation()
  const [documents, setDocuments] = useState<ReadingDocument[] | null>(null)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [deleting, setDeleting] = useState<ReadingDocument | null>(null)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    readingApi
      .documents(controller.signal)
      .then(rows => {
        if (!controller.signal.aborted) setDocuments(rows)
      })
      .catch((err: Error) => {
        if (!controller.signal.aborted) setError(err.message)
      })
    return () => controller.abort()
  }, [refresh])

  function addDocument(doc: ReadingDocument) {
    notifyReadingChanged()
    setError('')
    setDocuments(items => [
      ...(items ?? []).filter(d => d.source_type === 'example'),
      doc,
      ...(items ?? []).filter(
        d => d.source_type !== 'example' && d.document_id !== doc.document_id
      ),
    ])
  }

  async function remove() {
    if (!deleting || busy) return
    setBusy(true)
    setActionError('')
    try {
      await readingApi.remove(deleting.document_id)
      notifyReadingChanged()
      setDocuments(items => items?.filter(d => d.document_id !== deleting.document_id) ?? null)
      setDeleting(null)
    } catch (err) {
      setActionError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const recent = documents
    ?.filter(doc => doc.resume_article_id)
    .map(doc => ({ doc, article: resumeArticle(doc) }))
    .sort((a, b) => (b.article?.last_read_at ?? 0) - (a.article?.last_read_at ?? 0))[0]

  return (
    <LearningShell
      title={t('englishReading.title')}
      subtitle={t('englishReading.intro')}
      icon={BookOpen}
      back={false}
      action={
        <Link href={LANGUAGE_HOME} className={pageActionClass('secondary')}>
          <ArrowLeft size={14} aria-hidden />
          {t('navigation.languageLearning')}
        </Link>
      }
    >
      <div className={styles.libraryColumn}>
        {recent?.article && !error && (
          <Link
            className={styles.resume}
            prefetch={false}
            href={languageReadingArticleRoute(recent.doc.document_id, recent.article.article_id)}
          >
            <Bookmark size={21} aria-hidden />
            <div className="min-w-0 flex-1">
              <span>
                {t('englishReading.resume')} ·{' '}
                {t('englishReading.articlePosition', {
                  number: recent.article.article_index + 1,
                  total: recent.doc.articles.length,
                })}
                {recent.article.position &&
                  recent.article.position.progress > 0 &&
                  ` · ${t('englishReading.resumePercent', { percent: Math.round(recent.article.position.progress * 100) })}`}
              </span>
              <strong>{recent.article.title}</strong>
              <div className="truncate text-sm text-muted-foreground">{recent.doc.title}</div>
            </div>
            <ArrowRight size={19} aria-hidden />
          </Link>
        )}
        <ReadingImportPanel onImported={addDocument} disabled={documents === null && !error} />
        <h2 className="mb-3 text-base font-semibold">{t('englishReading.materials')}</h2>
        {error ? (
          <LearningErrorState
            message={error}
            onRetry={() => {
              setError('')
              setRefresh(n => n + 1)
            }}
          />
        ) : documents === null ? (
          <LearningSkeleton count={2} />
        ) : (
          <ul className="divide-y divide-border border-y border-border">
            {documents.map(doc => {
              const first = resumeArticle(doc)
              const example = doc.source_type === 'example'
              return (
                <li key={doc.document_id} className="flex items-start gap-4 py-5">
                  <span className={styles.bookTab} aria-hidden>
                    {example ? <BookOpen size={21} /> : <FileText size={21} />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <span className={styles.sourceBadge} data-example={example}>
                      {t(sourceLabels[doc.source_type])}
                    </span>
                    <h3 className="break-words font-serif text-xl font-semibold">
                      {first ? (
                        <Link
                          href={languageReadingArticleRoute(doc.document_id, first.article_id)}
                          className="hover:underline"
                        >
                          {doc.title}
                        </Link>
                      ) : (
                        doc.title
                      )}
                    </h3>
                    <p className="mt-1 text-xs text-muted-foreground">
                      <time dateTime={new Date(doc.created_at * 1000).toISOString()}>
                        {new Date(doc.created_at * 1000).toLocaleString(i18n.language, {
                          dateStyle: 'medium',
                          timeStyle: 'short',
                        })}
                      </time>
                      {first && doc.resume_article_id && (
                        <span>
                          {' '}
                          ·{' '}
                          {t('englishReading.articlePosition', {
                            number: first.article_index + 1,
                            total: doc.articles.length,
                          })}{' '}
                          · {t(readingStatus(first))}
                        </span>
                      )}
                      {doc.mastered_count > 0 && (
                        <span>
                          {' '}
                          · {t('englishReading.masteredCount', { count: doc.mastered_count })}
                        </span>
                      )}
                    </p>
                    <details className="mt-3 text-sm">
                      <summary className="w-fit cursor-pointer text-muted-foreground">
                        {t('englishReading.articleCount', { count: doc.articles.length })}
                      </summary>
                      <ol className="mt-2 list-decimal space-y-1 pl-6">
                        {doc.articles.map(a => (
                          <li key={a.article_id}>
                            <Link
                              className="hover:underline"
                              href={languageReadingArticleRoute(doc.document_id, a.article_id)}
                            >
                              {a.title}
                            </Link>
                            <span className="ml-2 text-xs text-muted-foreground">
                              {t(readingStatus(a))}
                            </span>
                          </li>
                        ))}
                      </ol>
                    </details>
                  </div>
                  {!example && (
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={t('englishReading.deleteNamed', { title: doc.title })}
                      onClick={() => {
                        setActionError('')
                        setDeleting(doc)
                      }}
                    >
                      <Trash2 size={16} />
                    </Button>
                  )}
                </li>
              )
            })}
          </ul>
        )}
        {documents?.length === 0 && (
          <p className="py-4 text-sm text-muted-foreground">{t('englishReading.empty')}</p>
        )}
      </div>
      <Dialog
        open={!!deleting}
        title={t('englishReading.deleteTitle')}
        busy={busy}
        alert
        size="sm"
        closeLabel={t('Close')}
        onClose={() => setDeleting(null)}
        footer={
          <>
            <Button
              variant="secondary"
              data-autofocus
              disabled={busy}
              onClick={() => setDeleting(null)}
            >
              {t('Cancel')}
            </Button>
            <Button variant="danger" loading={busy} onClick={remove}>
              {t('Delete')}
            </Button>
          </>
        }
      >
        <p className="text-sm">{t('englishReading.deleteBody', { title: deleting?.title })}</p>
        {actionError && <LearningErrorState message={actionError} />}
      </Dialog>
    </LearningShell>
  )
}
