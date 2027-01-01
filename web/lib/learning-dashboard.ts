import { scopedUrl } from '@/lib/workspace-scope'
import type { Book } from '@/lib/book-types'
import type { MasteryTopic } from '@/lib/learning-api'
import type { ReadingWorkspace } from '@/lib/reading-workspace-api'
import type { SessionSummary } from '@/lib/session-api'
import {
  bookRoute,
  languageReadingArticleRoute,
  masteryTopicRoute,
  readingCollectionRoute,
  practiceRoute,
} from '@/lib/learning-routes'
import { bookPageOf, masteryPathIdOf, readingWorkspaceIdOf, sessionRoute } from '@/lib/mastery-session'
import { sessionWorkspaceId } from '@/lib/session-api'

export type LearningKind = 'books' | 'mastery' | 'reading' | 'watching' | 'practice' | 'writing' | 'languageReading'
export type Located<T> = T & { content_workspace_id?: string; content_workspace_name?: string }
/** One Practice notebook entry as the learning index reads it: identity only, no answers. */
export interface PracticeEntry {
  id: number
  question: string
  created_at: number
  updated_at: number
  /** The practice session the entry was recorded in; a set's entries share it. */
  session_id?: string | null
  session_title?: string | null
  /** Where an entry without a session came from: an imported file, a book, a partner. */
  origin_type?: string
  origin_ref?: string
  material_id?: string
  material_title?: string
}
export interface WritingEntry {
  task_id: string
  title: string
  target_language: string
  created_at: string
  updated_at: string
  submission_count: number
  review_count: number
  has_draft: boolean
  word_count?: number
  draft_updated_at?: string
}
export interface LanguageReadingRecord {
  document_id: string
  title: string
  article_id: string
  article_index: number
  article_count: number
  mastered_count: number
  created_at: number
  updated_at: number
}
export interface LearningSources {
  books: Located<Book>[]
  mastery: Located<MasteryTopic>[]
  reading: Located<ReadingWorkspace>[]
  languageReading?: Located<LanguageReadingRecord>[]
  practice?: Located<PracticeEntry>[]
  watching: SessionSummary[]
  writing?: Located<WritingEntry>[]
}
export interface LearningActivity {
  key: string
  kind: LearningKind
  title: string
  href: string
  updatedAt: number
  createdAt: number
  progress?: number
  languageReading?: LanguageReadingRecord
  writingDraft?: { wordCount: number; editedAt: number }
  /** How many questions a collapsed practice set holds. */
  count?: number
  /** The individual questions of a collapsed practice set. */
  children?: LearningActivity[]
  /** The folder a mastery path is filed in; absent when Uncategorized. */
  folder?: { id: string; name: string }
}
export function isWatchingSession(session: SessionSummary): boolean {
  return (
    session.preferences?.workspace_mode === 'immersive_watching' ||
    session.preferences?.capability === 'immersive_watching'
  )
}
function practiceQuestionActivity(entry: Located<PracticeEntry>): LearningActivity {
  return {
    key: `practice:${entry.content_workspace_id || ''}:${entry.id}`,
    kind: 'practice' as const,
    title: entry.question,
    href: scopedUrl(
      practiceRoute(new URLSearchParams({ question: String(entry.id) }), ''),
      entry.content_workspace_id || ''
    ),
    updatedAt: entry.updated_at || entry.created_at,
    createdAt: entry.created_at || entry.updated_at,
  }
}

/**
 * The practice set an entry belongs to: the session it was recorded in or,
 * without one, its origin. An imported file, a book or a partner records its
 * questions without a session; each import is its own origin, so one file is
 * one set rather than a row per question.
 */
function practiceSet(entry: PracticeEntry): { id: string; title: string } | null {
  const sessionId = (entry.session_id ?? '').trim()
  if (sessionId) return { id: `session:${sessionId}`, title: (entry.session_title ?? '').trim() }
  const originRef = (entry.origin_ref ?? '').trim()
  if (!originRef) return null
  return {
    id: `origin:${entry.origin_type ?? ''}:${originRef}:${(entry.material_id ?? '').trim()}`,
    title: (entry.material_title ?? '').trim(),
  }
}

/**
 * Practice rows, one per practice set: the questions of one set collapse into
 * a single row titled by that set and counted, expandable to each question.
 * An entry without a set — or a set that holds only one — keeps a row of its
 * own, exactly as before.
 */
function practiceActivity(entries: readonly Located<PracticeEntry>[]): LearningActivity[] {
  const bySet = new Map<
    string,
    { id: string; title: string; questions: Located<PracticeEntry>[] }
  >()
  const rows: LearningActivity[] = []
  for (const entry of entries) {
    const set = practiceSet(entry)
    if (!set) {
      rows.push(practiceQuestionActivity(entry))
      continue
    }
    const groupKey = `${entry.content_workspace_id || ''}:${set.id}`
    const group = bySet.get(groupKey) ?? { ...set, questions: [] }
    group.title ||= set.title
    group.questions.push(entry)
    bySet.set(groupKey, group)
  }
  for (const { id, title: setTitle, questions } of bySet.values()) {
    if (questions.length === 1) {
      rows.push(practiceQuestionActivity(questions[0]))
      continue
    }
    const workspaceId = questions[0].content_workspace_id || ''
    const newest = questions.reduce((a, b) => ((b.updated_at || b.created_at) > (a.updated_at || a.created_at) ? b : a))
    const title = setTitle || newest.question
    rows.push({
      key: `practice:${workspaceId}:${id}`,
      kind: 'practice' as const,
      title,
      href: scopedUrl(practiceRoute(undefined, ''), workspaceId),
      updatedAt: Math.max(...questions.map(question => question.updated_at || question.created_at)),
      createdAt: Math.min(...questions.map(question => question.created_at || question.updated_at)),
      count: questions.length,
      children: questions
        .slice()
        .sort((a, b) => (b.updated_at || b.created_at) - (a.updated_at || a.created_at))
        .map(practiceQuestionActivity),
    })
  }
  return rows
}

/** Every activity across the surfaces, newest first. Archived paths are not work in progress. */
export function allLearningActivity(sources: LearningSources): LearningActivity[] {
  return [
    ...practiceActivity(sources.practice ?? []),
    ...(sources.languageReading ?? []).map(doc => ({
      key: `language-reading:${doc.content_workspace_id || ''}:${doc.document_id}`,
      kind: 'languageReading' as const,
      title: doc.title,
      href: scopedUrl(
        languageReadingArticleRoute(doc.document_id, doc.article_id, ''),
        doc.content_workspace_id || ''
      ),
      updatedAt: doc.updated_at,
      createdAt: doc.created_at,
      languageReading: doc,
    })),
    ...(sources.writing ?? []).map(item => ({
      key: `writing:${item.content_workspace_id || ''}:${item.task_id}`,
      kind: 'writing' as const,
      title: item.title,
      href: scopedUrl(`/learning/language/writing?task=${encodeURIComponent(item.task_id)}`, item.content_workspace_id || ''),
      updatedAt: Date.parse(item.updated_at) / 1000,
      createdAt: Date.parse(item.created_at) / 1000,
      writingDraft: {
        wordCount: item.word_count ?? 0,
        editedAt: Date.parse(item.draft_updated_at ?? item.updated_at) / 1000,
      },
    })),
    ...sources.books.map(book => ({
      key: `book:${book.content_workspace_id || ''}:${book.id}`,
      kind: 'books' as const,
      title: book.title,
      href: scopedUrl(bookRoute(book.id, null, ''), book.content_workspace_id || ''),
      updatedAt: book.updated_at,
      createdAt: book.created_at || book.updated_at,
      progress: (book.reading?.percent ?? 0) / 100,
    })),
    ...sources.mastery
      .filter(topic => topic.metadata.status === 'active')
      .map(topic => ({
        key: `topic:${topic.content_workspace_id || ''}:${topic.path_id}`,
        kind: 'mastery' as const,
        title: topic.name || topic.metadata.goal,
        href: scopedUrl(masteryTopicRoute(topic.path_id, ''), topic.content_workspace_id || ''),
        updatedAt: topic.updated_at,
        createdAt: topic.metadata.created_at || topic.updated_at,
        progress: topic.map.counts.total ? topic.map.counts.mastered / topic.map.counts.total : 0,
        ...(topic.metadata.folder_id && topic.folder_name
          ? { folder: { id: topic.metadata.folder_id, name: topic.folder_name } }
          : {}),
      })),
    ...sources.reading.map(workspace => ({
      key: `reading:${workspace.content_workspace_id || ''}:${workspace.workspace_id}`,
      kind: 'reading' as const,
      title: workspace.title,
      href: scopedUrl(
        readingCollectionRoute(workspace.workspace_id, ''),
        workspace.content_workspace_id || ''
      ),
      updatedAt: workspace.updated_at,
      createdAt: workspace.created_at || workspace.updated_at,
    })),
    ...sources.watching.filter(isWatchingSession).map(session => ({
      key: `session:${session.content_workspace_id || ''}:${session.session_id}`,
      kind: 'watching' as const,
      title: session.title,
      href: sessionRoute(session),
      updatedAt: session.updated_at,
      createdAt: session.created_at || session.updated_at,
    })),
  ].sort((a, b) => b.updatedAt - a.updatedAt || a.key.localeCompare(b.key))
}
/**
 * The learning record a conversation was held in — its path, collection or
 * book — keyed like ``allLearningActivity``, or null for one that names none.
 * The same links its route follows, so a conversation is filed exactly where
 * clicking it would take you.
 */
export function learningRecordKeyOf(session: SessionSummary): string | null {
  const workspace = sessionWorkspaceId(session)
  const pathId = masteryPathIdOf(session)
  if (pathId) return `topic:${workspace}:${pathId}`
  const collectionId = readingWorkspaceIdOf(session)
  if (collectionId) return `reading:${workspace}:${collectionId}`
  const book = bookPageOf(session)
  if (book) return `book:${workspace}:${book.bookId}`
  return null
}

/** Classify standalone conversations by the same context that owns their route. */
export function learningSessionKind(session: SessionSummary): LearningKind | 'language' | null {
  if (session.preferences?.listening_media) return 'language'
  if (masteryPathIdOf(session)) return 'mastery'
  if (readingWorkspaceIdOf(session)) return 'reading'
  if (bookPageOf(session)) return 'books'
  if (isWatchingSession(session)) return 'watching'
  return null
}

/**
 * Learning conversations filed under the records they belong to. A
 * conversation whose record is not listed (an archived path, a deleted
 * collection) stands on its own rather than disappearing with it; one that
 * *is* a record (a legacy watching session) is not repeated.
 */
export function fileLearningSessions(records: readonly LearningActivity[], sessions: readonly SessionSummary[]) {
  const keys = new Set(records.map(record => record.key))
  const children = new Map<string, SessionSummary[]>()
  const loose: SessionSummary[] = []
  for (const session of sessions) {
    if (keys.has(`session:${sessionWorkspaceId(session)}:${session.session_id}`)) continue
    const key = learningRecordKeyOf(session)
    if (key && keys.has(key)) children.set(key, [...(children.get(key) ?? []), session])
    else loose.push(session)
  }
  return { children, loose }
}

export function recentLearningActivity(sources: LearningSources): LearningActivity[] {
  return allLearningActivity(sources).slice(0, 6)
}
/**
 * What each surface holds right now: how much, and the one piece of it the
 * learner touched last. The hub's surface cards lead with that title, so a
 * surface they already use names their own work rather than a bare count.
 */
export function learningSurfaceStats(
  sources: LearningSources
): Record<LearningKind, { count: number; latest?: LearningActivity }> {
  const stats: Record<LearningKind, { count: number; latest?: LearningActivity }> = {
    books: { count: 0 },
    mastery: { count: 0 },
    reading: { count: 0 },
    watching: { count: 0 },
    practice: { count: 0 },
    languageReading: { count: 0 },
    writing: { count: 0 },
  }
  // Sorted newest first, so the first activity seen for a kind is its latest.
  for (const activity of allLearningActivity(sources)) {
    const stat = stats[activity.kind]
    stat.count += 1
    stat.latest ??= activity
  }
  return stats
}
export function learningTodos(sources: LearningSources) {
  return {
    reviews: sources.mastery.filter(
      topic => topic.metadata.status === 'active' && topic.reviews.some(review => review.due)
    ),
    books: sources.books
      .filter(book => book.status === 'paused' || book.status === 'compiling')
      .sort(
        (a, b) =>
          Number(b.status === 'paused') - Number(a.status === 'paused') ||
          b.updated_at - a.updated_at
      ),
  }
}
