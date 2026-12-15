'use client'

import Link from 'next/link'
import { useRouter } from 'next/navigation'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react'
import {
  ArrowLeft,
  BookOpenText,
  ChevronLeft,
  ChevronRight,
  ClipboardCheck,
  Languages,
  List,
  MessageSquare,
  Pencil,
  Undo2,
  X,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { LearningErrorState, LearningSkeleton } from '@/components/learning/LearningShell'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import {
  readingApi,
  notifyReadingChanged,
  type ReadingQuiz,
  type ReadingDocument,
  type ReadingWorkspace,
} from '@/lib/language-reading-api'
import { LANGUAGE_READING_HOME, languageReadingArticleRoute } from '@/lib/learning-routes'
import { ArticleChatPanel } from './ArticleChatPanel'
import { isEditableTarget } from '@/lib/shortcuts'
import { ReadingPassage } from './ReadingPassage'
import { readingStatus, splitPassage, type Evidence } from './readingText'
import { useReadingPosition } from './useReadingPosition'
import { useArticleTranslation } from './useArticleTranslation'
import { ReadingQuizSection } from './ReadingQuizSection'
import styles from './reading.module.css'

function GoalEditor({ doc }: { doc: ReadingDocument }) {
  const { t } = useTranslation()
  const [saved, setSaved] = useState(doc.goal_prompt)
  const [draft, setDraft] = useState(saved)
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function save(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const next = await readingApi.updateGoal(doc.document_id, draft)
      setSaved(next.goal_prompt)
      notifyReadingChanged()
      setEditing(false)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (editing)
    return (
      <form onSubmit={save} className="grid max-w-xl gap-2">
        <label className="grid gap-1 text-sm">
          {t('englishReading.optionalGoal')}
          <textarea
            rows={2}
            className={styles.input}
            maxLength={2000}
            value={draft}
            disabled={busy}
            onChange={e => setDraft(e.target.value)}
          />
        </label>
        <div className="flex gap-2">
          <Button type="submit" size="sm" loading={busy}>
            {t('englishReading.saveGoal')}
          </Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={() => setEditing(false)}>
            {t('Cancel')}
          </Button>
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </form>
    )
  return (
    <div className="flex flex-wrap items-center gap-2">
      {saved && (
        <p className="max-w-prose break-words text-sm">
          {t('englishReading.goal')} · {saved}
        </p>
      )}
      <button
        type="button"
        className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:underline"
        onClick={() => {
          setDraft(saved)
          setError('')
          setEditing(true)
        }}
      >
        <Pencil size={12} aria-hidden />
        {t(saved ? 'englishReading.editGoal' : 'englishReading.addGoal')}
      </button>
    </div>
  )
}

function Reader({ data }: { data: ReadingWorkspace }) {
  const { t } = useTranslation()
  const router = useRouter()
  const { article, document: doc } = data
  const siblings = doc.articles
  const previous = siblings[article.article_index - 1]
  const next = siblings[article.article_index + 1]
  const passage = useMemo(() => splitPassage(article.content), [article.content])
  const [contents, setContents] = useState(false)
  const [panel, setPanel] = useState<'quiz' | 'chat' | null>(data.quiz ? 'quiz' : null)
  const [selected, setSelected] = useState<number | null>(null)
  const [quote, setQuote] = useState<string | null>(null)
  const [highlight, setHighlight] = useState<Evidence | null>(null)
  const [showReturn, setShowReturn] = useState(false)
  const [quizStatus, setQuizStatus] = useState<'mastered' | 'in_progress' | null>(
    data.quiz?.completed ? 'mastered' : data.quiz ? 'in_progress' : null
  )
  const composer = useRef<HTMLTextAreaElement>(null)
  const quizPanel = useRef<HTMLDivElement>(null)
  const rail = useRef<HTMLElement>(null)
  const contentsButton = useRef<HTMLButtonElement>(null)
  const articleElement = useRef<HTMLElement>(null)
  const pendingJump = useRef<'question' | 'evidence' | 'sentence' | 'chat' | null>(null)
  const {
    view: readingView,
    progress,
    failed,
    retry,
    preservePosition,
    currentParagraph,
  } = useReadingPosition(article.article_id, siblings[article.article_index]?.position)
  const translation = useArticleTranslation(data, currentParagraph)
  const { byIndex, visible } = translation
  const dual = visible && data.translation_allowed !== false
  const busy = translation.phase === 'running' || translation.phase === 'connecting'
  const canResume = ['cancelled', 'failed', 'disconnected'].includes(translation.phase)
  const canQuiz = data.quiz_allowed !== false
  const focused = selected !== null
  const count = passage.sentences.length
  const quizButton = useRef<HTMLButtonElement>(null)
  const chatButton = useRef<HTMLButtonElement>(null)

  const selectSentence = useCallback(
    (index: number) => {
      if (index === selected || index < 0 || index >= count) return
      pendingJump.current = 'sentence'
      setSelected(index)
    },
    [count, selected]
  )

  function toggleFocus() {
    if (focused) setSelected(null)
    else {
      const row = passage.paragraphs[currentParagraph()]
      selectSentence(row?.items[0]?.index ?? 0)
    }
  }

  const highlightEvidence = useCallback(
    (evidence: string | null, number: number) => {
      const start = evidence ? article.content.indexOf(evidence) : -1
      setHighlight(start >= 0 && evidence ? { start, end: start + evidence.length, number } : null)
      setShowReturn(false)
    },
    [article.content]
  )

  function locateEvidence(evidence: string, number: number) {
    highlightEvidence(evidence, number)
    const start = article.content.indexOf(evidence)
    if (start < 0) return
    if (focused) {
      const sentence = passage.sentences.find(s => s.start + s.text.length > start)
      if (sentence) setSelected(sentence.index)
    }
    setContents(false)
    setShowReturn(true)
    pendingJump.current = 'evidence'
  }

  function returnToQuiz() {
    setPanel('quiz')
    setContents(false)
    setShowReturn(false)
    pendingJump.current = 'question'
  }

  function ask(text: string) {
    setQuote(text)
    setPanel('chat')
    setContents(false)
    pendingJump.current = 'chat'
    if (panel === 'chat') composer.current?.focus({ preventScroll: true })
  }

  function updateQuiz(quiz: ReadingQuiz) {
    setQuizStatus(quiz.completed ? 'mastered' : 'in_progress')
    notifyReadingChanged()
  }

  function togglePanel(which: 'quiz' | 'chat') {
    setContents(false)
    setPanel(current => (current === which ? null : which))
  }

  useLayoutEffect(() => {
    if (!pendingJump.current) preservePosition()
  }, [panel, contents, dual, byIndex, focused, preservePosition])

  useLayoutEffect(() => {
    const target = pendingJump.current
    if (!target) return
    pendingJump.current = null
    const behavior = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
      ? 'auto'
      : 'smooth'
    if (target === 'evidence') {
      const mark = articleElement.current?.querySelector('mark')
      mark?.focus({ preventScroll: true })
      mark?.scrollIntoView?.({ block: 'center', behavior })
    } else if (target === 'question') {
      const question =
        quizPanel.current?.querySelector<HTMLElement>('[data-current-question]') ??
        quizPanel.current?.querySelector<HTMLElement>('section')
      question?.focus({ preventScroll: true })
      question?.scrollIntoView?.({ block: 'nearest', behavior })
    } else if (target === 'sentence') {
      articleElement.current
        ?.querySelector('[data-active]')
        ?.scrollIntoView?.({ block: 'center', behavior })
    } else {
      composer.current?.focus({ preventScroll: true })
    }
  })

  useEffect(() => {
    if (!contents) return
    const current = rail.current?.querySelector<HTMLElement>('[aria-current=page]')
    current?.focus({ preventScroll: true })
    current?.scrollIntoView?.({ block: 'nearest' })
    function dismiss(event: PointerEvent) {
      if (
        event.target instanceof Node &&
        !rail.current?.contains(event.target) &&
        !contentsButton.current?.contains(event.target) &&
        rail.current &&
        getComputedStyle(rail.current).position === 'absolute'
      )
        setContents(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [contents])

  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.metaKey ||
        event.altKey ||
        event.ctrlKey ||
        event.shiftKey
      )
        return
      if (
        isEditableTarget(event.target) ||
        (event.target instanceof Element &&
          event.target.closest('input,select,[role=dialog],[role=menu],[data-selection-popover]'))
      )
        return
      if (window.getSelection()?.toString()) return
      if (event.key === 'Escape' && contents) {
        setContents(false)
        contentsButton.current?.focus()
        return
      }
      if (selected === null) return
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault()
        selectSentence(selected + (event.key === 'ArrowLeft' ? -1 : 1))
      } else if (event.key === 'Escape') setSelected(null)
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  }, [contents, selected, selectSentence])

  return (
    <>
      <header className={styles.toolbar}>
        <div className={styles.navTools}>
          <Link
            href={LANGUAGE_READING_HOME}
            className={styles.back}
            aria-label={t('englishReading.title')}
          >
            <ArrowLeft size={16} aria-hidden />
            <span>{t('englishReading.title')}</span>
          </Link>
          <button
            type="button"
            ref={contentsButton}
            aria-controls="reading-toc"
            aria-expanded={contents}
            onClick={() => setContents(!contents)}
          >
            <List size={16} aria-hidden />
            {t('englishReading.toc')}{' '}
            <span className="tabular-nums">
              {article.article_index + 1}/{siblings.length}
            </span>
          </button>
        </div>
        <div className={styles.studyTools}>
          <Tooltip
            label={t('englishReading.closeReading')}
            description={t('englishReading.sentenceKeys')}
          >
            <button type="button" aria-pressed={focused} onClick={toggleFocus} disabled={!count}>
              <BookOpenText size={16} aria-hidden />
              {t('englishReading.closeReading')}
            </button>
          </Tooltip>
          {data.translation_allowed !== false && (
            <Tooltip
              label={t('englishReading.immersive')}
              description={t('englishReading.bilingualHint')}
            >
              <button type="button" aria-pressed={dual} onClick={translation.toggle}>
                <Languages size={16} aria-hidden />
                {t('englishReading.bilingual')}
              </button>
            </Tooltip>
          )}
          <span className={styles.divider} />
          <button
            ref={chatButton}
            type="button"
            aria-expanded={panel === 'chat'}
            aria-controls="reading-chat"
            onClick={() => togglePanel('chat')}
          >
            <MessageSquare size={16} aria-hidden />
            {t('englishReading.askPanel')}
          </button>
          {canQuiz && (
            <button
              ref={quizButton}
              type="button"
              aria-expanded={panel === 'quiz'}
              aria-controls="reading-quiz"
              onClick={() => togglePanel('quiz')}
            >
              <ClipboardCheck size={16} aria-hidden />
              {t('englishReading.quizPanel')}
            </button>
          )}
        </div>
        <div
          className={styles.track}
          role="progressbar"
          aria-label={t('englishReading.position')}
          aria-valuenow={Math.round(progress * 100)}
        >
          <span style={{ width: Math.round(progress * 100) + '%' }} />
        </div>
      </header>
      {failed && (
        <div role="alert" className={styles.notice}>
          {t('englishReading.saveFailed')}
          <Button size="sm" variant="ghost" onClick={retry}>
            {t('Retry')}
          </Button>
        </div>
      )}
      {(busy || canResume) && (
        <div className={styles.notice}>
          <span role="status" className="tabular-nums">
            {translation.cancelFailed && busy
              ? t('englishReading.cancelFailed')
              : t(
                  busy
                    ? 'englishReading.translatingProgress'
                    : translation.phase === 'failed'
                      ? 'englishReading.translationFailed'
                      : translation.phase === 'disconnected'
                        ? 'englishReading.disconnected'
                        : 'englishReading.translationPaused',
                  { count: byIndex.size, total: passage.paragraphs.length }
                )}
          </span>
          {busy ? (
            <Button
              size="sm"
              variant="ghost"
              loading={translation.cancelling}
              disabled={translation.phase === 'connecting'}
              onClick={translation.cancel}
            >
              {t('englishReading.cancelTranslation')}
            </Button>
          ) : (
            <Button size="sm" variant="secondary" onClick={translation.resume}>
              {t('englishReading.resumeTranslation')}
            </Button>
          )}
        </div>
      )}
      <div className={styles.columns}>
        <nav
          id="reading-toc"
          ref={rail}
          hidden={!contents}
          className={styles.articleRail}
          aria-label={t('englishReading.contents')}
        >
          <h2>{t('englishReading.contents')}</h2>
          <ol>
            {siblings.map((a, index) => {
              const active = article.article_id === a.article_id
              const state = active ? { ...a, last_read_at: 1, quiz_status: quizStatus } : a
              return (
                <li key={a.article_id}>
                  <Link
                    href={languageReadingArticleRoute(doc.document_id, a.article_id)}
                    prefetch={false}
                    aria-current={active ? 'page' : undefined}
                    onClick={() => setContents(false)}
                  >
                    <span className="tabular-nums">{index + 1}</span>
                    <span>
                      {a.title}
                      <small data-mastery={state.quiz_status === 'mastered'}>
                        {t(readingStatus(state))}
                      </small>
                    </span>
                  </Link>
                </li>
              )
            })}
          </ol>
        </nav>
        <div className={styles.reader}>
          <div
            className={styles.readingScroll}
            ref={readingView}
            tabIndex={0}
            aria-label={t('englishReading.articleText')}
          >
            <div className={styles.readingColumn}>
              <p className={styles.documentTitle}>{doc.title}</p>
              <article ref={articleElement} aria-labelledby="english-article-title">
                <h1 id="english-article-title" lang="en" className={styles.articleTitle}>
                  {article.title}
                </h1>
                <div className={styles.articleMeta}>
                  <span>{t('englishReading.words', { count: article.word_count })}</span>
                  <GoalEditor doc={doc} />
                </div>
                <ReadingPassage
                  data={data}
                  passage={passage}
                  selected={selected}
                  select={selectSentence}
                  quote={ask}
                  evidence={highlight}
                  translations={dual ? byIndex : undefined}
                />
              </article>
              <div className={styles.endTools}>
                {canQuiz && panel !== 'quiz' && (
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<ClipboardCheck size={15} aria-hidden />}
                    onClick={returnToQuiz}
                  >
                    {t(
                      quizStatus === 'mastered'
                        ? 'englishReading.reviewQuiz'
                        : quizStatus
                          ? 'englishReading.continueQuiz'
                          : 'englishReading.quiz'
                    )}
                  </Button>
                )}
                <nav className={styles.switcher} aria-label={t('englishReading.articles')}>
                  {previous ? (
                    <Link
                      aria-label={t('englishReading.previous')}
                      href={languageReadingArticleRoute(doc.document_id, previous.article_id)}
                    >
                      <ChevronLeft size={18} />
                    </Link>
                  ) : (
                    <button aria-label={t('englishReading.previous')} disabled>
                      <ChevronLeft size={18} />
                    </button>
                  )}
                  <select
                    aria-label={t('englishReading.chooseArticle')}
                    value={article.article_id}
                    onChange={event =>
                      router.push(languageReadingArticleRoute(doc.document_id, event.target.value))
                    }
                  >
                    {siblings.map(a => (
                      <option key={a.article_id} value={a.article_id}>
                        {a.article_index + 1}. {a.title}
                      </option>
                    ))}
                  </select>
                  {next ? (
                    <Link
                      aria-label={t('englishReading.next')}
                      href={languageReadingArticleRoute(doc.document_id, next.article_id)}
                    >
                      <ChevronRight size={18} />
                    </Link>
                  ) : (
                    <button aria-label={t('englishReading.next')} disabled>
                      <ChevronRight size={18} />
                    </button>
                  )}
                </nav>
              </div>
            </div>
          </div>
          {(focused || (highlight && (showReturn || panel !== 'quiz'))) && (
            <div className={styles.readerBar}>
              {focused && (
                <div className={styles.pager}>
                  <button
                    type="button"
                    aria-label={t('englishReading.previousSentence')}
                    aria-keyshortcuts="ArrowLeft"
                    onClick={() => selectSentence(selected - 1)}
                    disabled={selected === 0}
                  >
                    <ChevronLeft size={18} />
                  </button>
                  <span aria-live="polite" className="tabular-nums">
                    {t('englishReading.sentenceNumber', { number: selected + 1, total: count })}
                  </span>
                  <button
                    type="button"
                    aria-label={t('englishReading.nextSentence')}
                    aria-keyshortcuts="ArrowRight"
                    onClick={() => selectSentence(selected + 1)}
                    disabled={selected === count - 1}
                  >
                    <ChevronRight size={18} />
                  </button>
                </div>
              )}
              {highlight && (showReturn || panel !== 'quiz') && (
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Undo2 size={14} />}
                  onClick={returnToQuiz}
                >
                  {t('englishReading.returnToQuestion', { number: highlight.number })}
                </Button>
              )}
            </div>
          )}
        </div>
        <div className={styles.toolsPanel} hidden={!panel}>
          <button
            type="button"
            className={styles.closePanel}
            aria-label={t('englishReading.collapsePanel')}
            onClick={() => {
              setPanel(null)
              ;(panel === 'quiz' ? quizButton : chatButton).current?.focus()
            }}
          >
            <X size={17} />
          </button>
          <div id="reading-chat" hidden={panel !== 'chat'}>
            <ArticleChatPanel
              articleId={article.article_id}
              initialMessages={data.chat}
              quote={quote}
              clearQuote={() => setQuote(null)}
              composerRef={composer}
              active={panel === 'chat'}
            />
          </div>
          {canQuiz && (
            <div id="reading-quiz" ref={quizPanel} hidden={panel !== 'quiz'}>
              <ReadingQuizSection
                articleId={article.article_id}
                initialQuiz={data.quiz}
                onHighlightEvidence={highlightEvidence}
                onScrollToEvidence={locateEvidence}
                onUpdate={updateQuiz}
              />
            </div>
          )}
        </div>
      </div>
    </>
  )
}

export function LanguageReadingWorkspace({
  documentId,
  articleId,
}: {
  documentId: string
  articleId: string
}) {
  const { t } = useTranslation()
  const [data, setData] = useState<ReadingWorkspace | null>(null)
  const [failure, setFailure] = useState<{
    documentId: string
    articleId: string
    message: string
  } | null>(null)
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    readingApi
      .workspace(documentId, articleId, controller.signal)
      .then(result => {
        if (!controller.signal.aborted) {
          setData(result)
          setFailure(null)
        }
      })
      .catch((err: Error) => {
        if (!controller.signal.aborted) setFailure({ documentId, articleId, message: err.message })
      })
    return () => controller.abort()
  }, [documentId, articleId, refresh])
  const ready = data?.article.article_id === articleId && data.document.document_id === documentId
  return (
    <section className={styles.workspace}>
      <div className={styles.page}>
        {failure?.documentId === documentId && failure.articleId === articleId ? (
          <>
            <Link href={LANGUAGE_READING_HOME} className={styles.back}>
              <ArrowLeft size={15} />
              {t('englishReading.title')}
            </Link>
            <LearningErrorState
              message={failure.message}
              onRetry={() => {
                setFailure(null)
                setRefresh(n => n + 1)
              }}
            />
          </>
        ) : ready ? (
          <Reader data={data} key={articleId} />
        ) : (
          <LearningSkeleton />
        )}
      </div>
    </section>
  )
}
