import { scopedUrl } from '@/lib/workspace-scope'
import type { Book } from '@/lib/book-types'
import type { MasteryTopic } from '@/lib/learning-api'
import type { ReadingWorkspace } from '@/lib/reading-workspace-api'
import type { SessionSummary } from '@/lib/session-api'
import {
  bookRoute,
  masteryTopicRoute,
  readingCollectionRoute,
  practiceRoute,
} from '@/lib/learning-routes'
import { bookPageOf, masteryPathIdOf, readingWorkspaceIdOf, sessionRoute } from '@/lib/mastery-session'
import { sessionWorkspaceId } from '@/lib/session-api'

export type LearningKind = 'books' | 'mastery' | 'reading' | 'watching' | 'practice'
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
export interface LearningSources {
  books: Located<Book>[]
  mastery: Located<MasteryTopic>[]
  reading: Located<ReadingWorkspace>[]
  practice?: Located<PracticeEntry>[]
  watching: SessionSummary[]
}
export interface LearningActivity {
  key: string
  kind: LearningKind
  title: string
  href: string
  updatedAt: number
  createdAt: number
  progress?: number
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
interface ShieldedCode {
  start: number
  end: number
  body: string
}

function fenceSpans(question: string): ShieldedCode[] {
  const spans: ShieldedCode[] = []
  for (const match of question.matchAll(/```[^\n`]*\n[\s\S]*?```/g)) {
    const raw = match[0]
    const openLength = raw.match(/^`+/)?.[0].length ?? 3
    const closeLength = raw.match(/`+$/)?.[0].length ?? 3
    const body = raw.slice(openLength, raw.length - closeLength).replace(/^[^\n]*\n/, '')
    spans.push({ start: match.index ?? 0, end: (match.index ?? 0) + raw.length, body })
  }
  return spans
}

function inlineCodeSpans(question: string): ShieldedCode[] {
  // Pair a run of backticks with a later run of the same length. A shorter
  // run inside, such as the single tick in ``foo ` bar``, stays in the body.
  const spans: ShieldedCode[] = []
  let index = 0
  while (index < question.length) {
    if (question[index] !== '`') {
      index += 1
      continue
    }
    if (question[index - 1] === '\\') {
      let escaped = 0
      while (index + escaped < question.length && question[index + escaped] === '`') escaped += 1
      index += escaped
      continue
    }
    let opener = 0
    while (index + opener < question.length && question[index + opener] === '`') opener += 1
    let cursor = index + opener
    let closer = -1
    while (cursor < question.length) {
      if (question[cursor] !== '`') {
        cursor += 1
        continue
      }
      let run = 0
      while (cursor + run < question.length && question[cursor + run] === '`') run += 1
      if (run === opener) {
        closer = cursor
        break
      }
      cursor += run
    }
    if (closer < 0) {
      index += opener
      continue
    }
    spans.push({
      start: index,
      end: closer + opener,
      body: question.slice(index + opener, closer),
    })
    index = closer + opener
  }
  return spans
}

function stripMarkdownSegment(segment: string, prefix: string, bridgeCode = false): string {
  const linked = segment
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
  const marked = prefix + linked
  // A bridged span must not let `.` swallow a later `**` and close on the wrong one.
  const bold = bridgeCode
    ? /(?<![\w*])(\*\*|__)((?:(?!\1).)+?)\1(?![\w*])/g
    : /(?<![\w*])(\*\*|__)(.+?)\1(?![\w*])/g
  const stripped = marked
    .replace(bold, '$2')
    .replace(/(?<![\w~])~~(.+?)~~(?![\w~])/g, '$1')
    .replace(/(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])/g, '$1')
  return prefix ? stripped.slice(prefix.length) : stripped
}

function glueAfter(body: string): string {
  const tail = body.slice(-1)
  return /[\w]/.test(tail) ? `\uE001${tail}` : ''
}

/** Hold inline code out of the emphasis pass, then put the visible body back. */
function stripChunk(segment: string, prefix: string): string {
  const spans = inlineCodeSpans(segment)
  if (spans.length === 0) return stripMarkdownSegment(segment, prefix)
  let masked = ''
  let cursor = 0
  const bodies: string[] = []
  for (const span of spans) {
    masked += segment.slice(cursor, span.start)
    bodies.push(span.body)
    masked += `\uE000${bodies.length - 1}\uE000${glueAfter(span.body)}`
    cursor = span.end
  }
  masked += segment.slice(cursor)
  const stripped = stripMarkdownSegment(masked, prefix, true)
  return stripped.replace(/\uE000(\d+)\uE000(?:\uE001.)?/g, (_match, index: string) => {
    return bodies[Number(index)] ?? ''
  })
}

/**
 * A question as a one-line title: markdown flattened, whitespace collapsed.
 *
 * The bank stores the question exactly as the tutor wrote it, so a row can
 * carry `**emphasis**`, backticks or a fenced block — none of which belong in
 * a navigation row or a card title. Inline code stays literal, so
 * `` `2**3` **幂** `` stays `2**3 幂`. An operator glued to a span, such as
 * `` `n`**2 ``, is not emphasis. A bold wrapper may still contain one:
 * `` **bold `code` text** `` flattens to `bold code text`. A longer opener
 * can contain a shorter tick: `` ``foo ` bar`` `` stays `foo ` bar`.
 */
export function questionTitle(question: string): string {
  const fences = fenceSpans(question)
  let cursor = 0
  let prefix = ''
  let flattened = ''
  for (const fence of fences) {
    if (cursor < fence.start) flattened += stripChunk(question.slice(cursor, fence.start), prefix)
    flattened += fence.body
    const tail = fence.body.slice(-1)
    prefix = /[\w]/.test(tail) ? tail : ''
    cursor = fence.end
  }
  if (cursor < question.length) flattened += stripChunk(question.slice(cursor), prefix)
  return flattened.replace(/\s+/g, ' ').trim()
}

function practiceQuestionActivity(entry: Located<PracticeEntry>): LearningActivity {
  return {
    key: `practice:${entry.content_workspace_id || ''}:${entry.id}`,
    kind: 'practice' as const,
    title: questionTitle(entry.question),
    href: scopedUrl(
      practiceRoute(new URLSearchParams({ question: String(entry.id) }), ''),
      entry.content_workspace_id || ''
    ),
    updatedAt: entry.updated_at || entry.created_at,
    createdAt: entry.created_at || entry.updated_at,
  }
}

/**
 * The origin the store mints per row when it migrated a pre-origin entry:
 * ``legacy:<id>``. It names one question, never a set shared with its
 * neighbours, so it is not an origin — reading it as one gave every migrated
 * question-bank row a learning record of its own (#3282).
 */
const SYNTHETIC_ORIGIN_REF = /^legacy:\d+$/i

/**
 * The practice set an entry belongs to: the session it was recorded in or,
 * without one, its origin. An imported file, a book or a partner records its
 * questions without a session; each import is its own origin, so one file is
 * one set rather than a row per question.
 *
 * Migrated rows share a bank instead of an origin, so they fold into the
 * bank's own bucket by kind. An entry naming nothing at all — no session, no
 * origin — is a one-off question and keeps a row of its own.
 */
function practiceSet(entry: PracticeEntry): { id: string; title: string } | null {
  const sessionId = (entry.session_id ?? '').trim()
  if (sessionId) return { id: `session:${sessionId}`, title: (entry.session_title ?? '').trim() }
  const originRef = (entry.origin_ref ?? '').trim()
  if (!originRef) return null
  const title = (entry.material_title ?? '').trim()
  if (SYNTHETIC_ORIGIN_REF.test(originRef)) {
    return { id: `bank:${entry.origin_type ?? ''}`, title }
  }
  return {
    id: `origin:${entry.origin_type ?? ''}:${originRef}:${(entry.material_id ?? '').trim()}`,
    title,
  }
}

/**
 * Practice rows, one per practice set: the questions of one set collapse into
 * a single row titled by that set and counted, expandable to each question.
 * An entry without a set — a one-off question, or a set that holds only one —
 * keeps a row of its own, exactly as before.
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
    const title = setTitle || questionTitle(newest.question)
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
export function learningSessionKind(session: SessionSummary): LearningKind | null {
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
