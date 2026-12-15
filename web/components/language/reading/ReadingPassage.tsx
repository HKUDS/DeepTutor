'use client'

import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { Languages, Loader2, MessageSquareQuote, RefreshCw, ScanText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import {
  readingApi,
  type ReadingWorkspace,
  type SentenceAnalysis,
} from '@/lib/language-reading-api'
import { ArticleSelectionPopover } from './ArticleSelectionPopover'
import type { Evidence, Passage, Sentence } from './readingText'
import styles from './reading.module.css'

type Detail = {
  translation?: string
  analysis?: SentenceAnalysis
  open?: 'translation' | 'analysis'
  pending?: 'translation' | 'analysis'
  error?: 'translation' | 'analysis'
}

function marked(text: string, start: number, evidence: Evidence | null) {
  if (!evidence || start >= evidence.end || start + text.length <= evidence.start) return text
  const from = Math.max(0, evidence.start - start)
  const to = Math.min(text.length, evidence.end - start)
  return (
    <Fragment key={'mark-' + start}>
      {text.slice(0, from)}
      <mark tabIndex={-1}>{text.slice(from, to)}</mark>
      {text.slice(to)}
    </Fragment>
  )
}

function annotated(sentence: Sentence, analysis: SentenceAnalysis, evidence: Evidence | null) {
  const nodes: ReactNode[] = []
  let index = 0
  for (const part of analysis.parts) {
    const start = sentence.text.indexOf(part.text, index)
    if (start < 0) return marked(sentence.text, sentence.start, evidence)
    if (index < start)
      nodes.push(marked(sentence.text.slice(index, start), sentence.start + index, evidence))
    nodes.push(
      <span key={start} data-role={part.role}>
        {marked(part.text, sentence.start + start, evidence)}
      </span>
    )
    index = start + part.text.length
  }
  if (index < sentence.text.length)
    nodes.push(marked(sentence.text.slice(index), sentence.start + index, evidence))
  return nodes
}

const labels = {
  subject: 'englishReading.subject',
  verb: 'englishReading.verb',
  object: 'englishReading.object',
  complement: 'englishReading.complement',
  main: 'englishReading.mainClause',
  clause: 'englishReading.clause',
  modifier: 'englishReading.modifier',
  link: 'englishReading.connector',
}

export function ReadingPassage({
  data,
  passage,
  selected,
  select,
  quote,
  evidence,
  translations,
}: {
  data: ReadingWorkspace
  passage: Passage
  selected: number | null
  select: (index: number) => void
  quote: (text: string) => void
  evidence: Evidence | null
  translations?: ReadonlyMap<number, string>
}) {
  const { t, i18n } = useTranslation()
  const [details, setDetails] = useState<Record<number, Detail>>({})
  const pending = useRef(new Map<number, AbortController>())
  useEffect(() => {
    const requests = pending.current
    return () => {
      for (const task of requests.values()) task.abort()
      requests.clear()
    }
  }, [])

  async function show(sentence: Sentence, kind: 'translation' | 'analysis', force = false) {
    const i = sentence.index
    const current = details[i]
    const patch = (next: Partial<Detail>) =>
      setDetails(prev => ({
        ...prev,
        [i]: { ...prev[i], ...next },
      }))
    if (pending.current.has(i)) return
    if (!force && current?.open === kind && !current.error) {
      patch({ open: undefined })
      return
    }
    patch({ open: kind, error: undefined })
    if (!force && current?.[kind]) return
    const controller = new AbortController()
    pending.current.set(i, controller)
    patch({ pending: kind })
    try {
      const article = data.article
      if (kind === 'analysis') {
        // Browser ranges count UTF-16 code units. Python offsets count Unicode code points.
        const start = Array.from(article.content.slice(0, sentence.start)).length
        const analysis = await readingApi.analyzeSentence(
          article.article_id,
          start,
          sentence.text,
          force,
          controller.signal
        )
        if (!controller.signal.aborted) patch({ analysis, translation: analysis.translation })
      } else {
        const value = await readingApi.translate(
          article.article_id,
          sentence.text,
          sentence.text,
          controller.signal
        )
        if (!controller.signal.aborted) patch({ translation: value.translation })
      }
    } catch {
      if (!controller.signal.aborted) patch({ error: kind })
    } finally {
      if (pending.current.get(i) === controller) {
        pending.current.delete(i)
        patch({ pending: undefined })
      }
    }
  }

  function actions(sentence: Sentence, info: Detail) {
    const analysis = info.open === 'analysis' ? info.analysis : undefined
    return (
      <div lang={i18n?.resolvedLanguage} className={styles.sentenceTools}>
        <div className="flex flex-wrap items-center gap-1">
          {data.translation_allowed !== false && (
            <button
              type="button"
              aria-expanded={info.open === 'translation'}
              disabled={!!info.pending}
              onClick={() => void show(sentence, 'translation')}
            >
              <Languages size={15} aria-hidden />
              {t('englishReading.thisTranslation')}
            </button>
          )}
          {data.analysis_allowed !== false && (
            <button
              type="button"
              aria-expanded={info.open === 'analysis'}
              disabled={!!info.pending}
              onClick={() => void show(sentence, 'analysis')}
            >
              <ScanText size={15} aria-hidden />
              {t('englishReading.analyze')}
            </button>
          )}
          <button type="button" onClick={() => quote(sentence.text)}>
            <MessageSquareQuote size={15} aria-hidden />
            {t('englishReading.ask')}
          </button>
        </div>
        {info.pending && (
          <div role="status" className="flex items-center gap-2 text-muted-foreground">
            <Loader2 size={14} className="motion-safe:animate-spin" aria-hidden />
            {t(
              info.pending === 'analysis'
                ? 'englishReading.analyzing'
                : 'englishReading.translating'
            )}
          </div>
        )}
        {info.error && (
          <div role="alert" className="text-destructive">
            {t(
              info.error === 'analysis'
                ? 'englishReading.analysisFailed'
                : 'englishReading.sentenceTranslationFailed'
            )}
            <button type="button" onClick={() => void show(sentence, info.error!, true)}>
              {t('Retry')}
            </button>
          </div>
        )}
        {info.open && info.translation && (
          <div className={styles.sentenceDetail} lang="zh">
            <div>{info.translation}</div>
            {analysis && (
              <>
                <div className="mt-2 text-muted-foreground">{analysis.structure}</div>
                <dl className={styles.analysisParts}>
                  {analysis.parts.map((part, index) => (
                    <div key={index}>
                      <dt>
                        <span data-role={part.role}>{t(labels[part.role])}</span>{' '}
                        <b lang="en">{part.text}</b>
                      </dt>
                      <dd>{part.explanation}</dd>
                    </div>
                  ))}
                </dl>
                <button
                  type="button"
                  disabled={!!info.pending}
                  onClick={() => void show(sentence, 'analysis', true)}
                >
                  <RefreshCw size={13} aria-hidden />
                  {t('englishReading.reanalyze')}
                </button>
              </>
            )}
          </div>
        )}
      </div>
    )
  }

  return (
    <ArticleSelectionPopover
      articleId={data.article.article_id}
      content={data.article.content}
      sentences={passage.sentences}
      enabled={data.translation_allowed !== false}
      onQuote={quote}
    >
      {passage.paragraphs.map((p, index) => (
        <div key={p.start} data-paragraph={index} className={styles.paragraph}>
          {selected === null ? (
            <p data-start={p.start} lang="en">
              {marked(p.text, p.start, evidence)}
            </p>
          ) : (
            p.items.map(sentence => {
              const active = selected === sentence.index
              const info = details[sentence.index] ?? {}
              return (
                <div
                  className={styles.sentence}
                  key={sentence.index}
                  data-active={active || undefined}
                >
                  <button
                    type="button"
                    lang="en"
                    data-sentence={sentence.index}
                    data-start={sentence.start}
                    aria-current={active ? 'step' : undefined}
                    className={styles.sentenceText}
                    onClick={() => {
                      if (!window.getSelection()?.toString().trim()) select(sentence.index)
                    }}
                  >
                    {active && info.analysis && info.open === 'analysis'
                      ? annotated(sentence, info.analysis, evidence)
                      : marked(sentence.text, sentence.start, evidence)}
                  </button>
                  {active && actions(sentence, info)}
                </div>
              )
            })
          )}
          {translations?.has(index) && (
            <p lang="zh" className={styles.chinese}>
              {translations.get(index)}
            </p>
          )}
        </div>
      ))}
    </ArticleSelectionPopover>
  )
}
