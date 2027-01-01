'use client'
import { useTranslation } from 'react-i18next'
import { OverviewRow, Status, matches } from './NavigationPrimitives'
import { RecordGroups, RecordHeader, RecordTime, useRecordView, type RecordView } from './RecordList'
import { useLayoutEffect, useState, type ReactNode } from 'react'
import Link from 'next/link'
import { usePathname, useSearchParams } from 'next/navigation'
import { ChevronDown, ChevronRight, ClipboardList, LayoutGrid, MessageCircle, MoreHorizontal, Plus, Trash2 } from 'lucide-react'
import { LANGUAGE_LEARNING, learningSurface } from '@/components/learning/surfaces'
import { sessionKindOf } from './SessionAvatar'
import { allLearningActivity, fileLearningSessions, learningSessionKind, type LearningActivity, type LearningKind } from '@/lib/learning-dashboard'
import { isNavigationTargetActive } from '@/lib/navigation'
import { useLearningIndex } from '@/hooks/useLearningIndex'
import { useSidebarDrawer } from '@/components/layout/AppShell'
import { browserStorage } from '@/shared/storage'
import { displaySessionTitle } from '@/lib/session-title'
import { groupByFolder, type FolderRef } from '@/lib/mastery-folders'
import type { SessionSummary } from '@/lib/session-api'
import { activeWorkspaceId, scopedUrl, workspaceIdOf } from '@/lib/workspace-scope'
import { notify } from '@/lib/notifications'
import { notifySessionsChanged } from '@/lib/session-events'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import { removeWritingTask } from '@/lib/writing-tasks-api'

const OPEN_KEY = 'deeptutor.navigation.learning.open'
const FILTER_KINDS = ['mastery', 'practice', 'books', 'reading', 'writing', LANGUAGE_LEARNING.kind] as const
type KindFilter = 'all' | (typeof FILTER_KINDS)[number]

function matchesKind(
  kind: LearningKind | typeof LANGUAGE_LEARNING.kind | null,
  filter: KindFilter
) {
  if (filter === LANGUAGE_LEARNING.kind) return kind === LANGUAGE_LEARNING.kind || kind === 'writing' || kind === 'languageReading'
  return filter === 'all' || (kind === 'watching' ? 'reading' : kind) === filter
}

/** The learning conversations of this workspace, and how to draw a few of them. */
export interface LearningSessions {
  rows: readonly SessionSummary[]
  activeSessionId: string | null
  /** The shell's own conversation rows, actions included. */
  render: (rows: SessionSummary[]) => ReactNode
}

type Row =
  | { kind: 'record'; key: string; record: LearningActivity; sessions: SessionSummary[]; time: number }
  | { kind: 'session'; key: string; session: SessionSummary; time: number }

function readOpen(): Record<string, boolean> {
  try {
    return JSON.parse(browserStorage.readRaw('local', OPEN_KEY) ?? '{}') as Record<string, boolean>
  } catch {
    return {}
  }
}

/**
 * Learning records with their conversations underneath: a path, a collection
 * or a book is one entry, and what was said while studying it is filed inside
 * it rather than in a second list beside it.
 */
export function LearningNavigation({
  sessions,
  active = true,
}: {
  sessions?: LearningSessions
  active?: boolean
}) {
  const { t } = useTranslation()
  const { sources, loading, failed, retry } = useLearningIndex(active)
  const view = useRecordView('deeptutor.navigation.learning.sort')
  const [kindFilter, setKindFilter] = useState<KindFilter>('all')
  const pathname = usePathname()
  const query = new URLSearchParams(useSearchParams().toString())
  // A collapsed practice set opens on the question being practised, the same
  // fallback that opens a record on the conversation being read — unless the
  // learner stored a collapse preference for it.
  const practicing = (record: LearningActivity) =>
    (record.children ?? []).some(child => isNavigationTargetActive(child.href, pathname, query))
  const [open, setOpen] = useState<Record<string, boolean>>({})
  useLayoutEffect(() => {
    // Restore which records were left open before paint, without a mismatch.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOpen(readOpen())
  }, [])
  const { sort } = view
  const at = (session: SessionSummary) => (sort === 'createdAt' ? session.created_at : session.updated_at)
  const placeholder = t('New chat')
  const titleOf = (session: SessionSummary) => displaySessionTitle(session.title, placeholder)
  const matchesSession = (session: SessionSummary) =>
    matches(titleOf(session), view.query) ||
    (sessionKindOf(session) === 'listening' && matches(t('languageLearning.listening'), view.query))
  const records = allLearningActivity(sources)
  const filed = fileLearningSessions(records, sessions?.rows ?? [])
  const rows: Row[] = [
    ...records.map(record => {
      const children = filed.children.get(record.key) ?? []
      // A record is as recent as the latest conversation held in it.
      const time = sort === 'createdAt' ? record.createdAt : Math.max(record.updatedAt, ...children.map(at))
      return { kind: 'record' as const, key: record.key, record, sessions: children, time }
    }),
    ...filed.loose.map(session => ({ kind: 'session' as const, key: session.session_id, session, time: at(session) })),
  ]
    // File conversations before filtering, so hidden parents do not leave loose chats behind.
    .filter(row => matchesKind(row.kind === 'record' ? row.record.kind : learningSessionKind(row.session), kindFilter))
    .filter(row =>
      row.kind === 'session'
        ? matchesSession(row.session)
        : matches(
            `${row.record.title} ${t(learningSurface(row.record.kind).title)} ${row.record.folder?.name ?? ''}`,
            view.query
          ) ||
          (row.record.languageReading && matches(t(LANGUAGE_LEARNING.title), view.query)) ||
          row.sessions.some(matchesSession) ||
          (row.record.children ?? []).some(child => matches(child.title, view.query))
    )
    .sort((a, b) => b.time - a.time || a.key.localeCompare(b.key))
  const toggle = (key: string, next: boolean) =>
    setOpen(previous => {
      const value = { ...previous, [key]: next }
      browserStorage.writeRaw('local', OPEN_KEY, JSON.stringify(value))
      return value
    })
  // Paths are grouped by folder only under the Mastery Path filter: in "All"
  // a folder would be split across the day groups, so there each path just
  // carries its folder's name.
  const byFolder = kindFilter === 'mastery' && rows.some(row => row.kind === 'record' && row.record.folder)
  const renderRow = (row: Row) =>
    row.kind === 'session' ? (
      <div key={row.key} className="dt-record-loose">{sessions?.render([row.session])}</div>
    ) : (
      <RecordNode
        key={row.key}
        record={row.record}
        time={row.time}
        sessions={row.sessions}
        render={sessions?.render}
        folder={kindFilter === 'all' ? row.record.folder?.name : undefined}
        open={
          (view.query.trim() !== '' &&
            ((row.record.children ?? []).some(child => matches(child.title, view.query)) ||
              row.sessions.some(session => matches(titleOf(session), view.query)))) ||
          (open[row.key] ??
            (row.sessions.some(session => session.session_id === sessions?.activeSessionId) ||
              practicing(row.record)))
        }
        onToggle={next => toggle(row.key, next)}
      />
    )
  return (
    <div className="dt-learning-navigation">
      <OverviewRow href="/learning/new" label={t('navigation.createLearning')} icon={Plus} />
      <OverviewRow
        href="/learning"
        label={t('navigation.allLearning')}
        icon={LayoutGrid}
      />
      <RecordHeader
        title={t('navigation.learningRecords')}
        count={rows.length}
        view={view}
        searchLabel={t('navigation.searchLearning')}
        filter={{
          label: t('Filter by type'),
          options: [
            { value: 'all', label: t('All') },
            ...FILTER_KINDS.map(kind => ({ value: kind, label: t(kind === LANGUAGE_LEARNING.kind ? LANGUAGE_LEARNING.title : learningSurface(kind).title) })),
          ],
          value: kindFilter,
          none: 'all',
          onChange: (kind: KindFilter) => {
            setKindFilter(kind)
            view.resetLimit()
          },
        }}
      />
      <div
        className="dt-learning-record-list"
        role="region"
        aria-label={t('navigation.learningRecords')}
        tabIndex={0}
      >
        <Status loading={loading} error={failed.length > 0} retry={retry} />
        {byFolder ? (
          <FolderRecordGroups
            rows={rows}
            view={view}
            folderOf={row => (row.kind === 'record' ? (row.record.folder ?? null) : null)}
            renderRow={renderRow}
            open={open}
            onToggle={toggle}
          />
        ) : (
          <RecordGroups
            rows={rows}
            view={view}
            time={row => row.time}
            renderRow={renderRow}
            empty={
              !loading &&
              !failed.length && (
                <p className="dt-navigation-empty">
                  {t(view.query || kindFilter !== 'all' ? 'navigation.noResults' : 'navigation.noLearning')}
                </p>
              )
            }
          />
        )}
      </div>
    </div>
  )
}

/**
 * Rows under collapsible folder headings, Uncategorized last; each heading
 * remembers being collapsed in the same store as the records' own disclosure.
 */
function FolderRecordGroups<T>({
  rows,
  view,
  folderOf,
  renderRow,
  open,
  onToggle,
}: {
  rows: readonly T[]
  view: RecordView
  folderOf: (row: T) => FolderRef | null
  renderRow: (row: T) => ReactNode
  open: Record<string, boolean>
  onToggle: (key: string, open: boolean) => void
}) {
  const { t } = useTranslation()
  return (
    <>
      {groupByFolder(rows.slice(0, view.limit), folderOf).map(group => {
        const key = `folder:${group.id}`
        const expanded = open[key] ?? true
        return (
          <section className="dt-record-group" key={key}>
            <h2>
              <button
                type="button"
                className="dt-record-folder-toggle"
                aria-expanded={expanded}
                onClick={() => onToggle(key, !expanded)}
              >
                <ChevronRight size={12} strokeWidth={2} aria-hidden />
                <span className="min-w-0 truncate">{group.id ? group.name : t('Uncategorized')}</span>
                <span className="dt-navigation-count">{group.items.length}</span>
              </button>
            </h2>
            {expanded && group.items.map(renderRow)}
          </section>
        )
      })}
      {rows.length > view.limit && (
        <button type="button" className="dt-navigation-row w-full" onClick={view.more}>
          <ChevronDown size={15} />
          {t('Show more')}
        </button>
      )}
    </>
  )
}

/** One record; its icon turns into the disclosure for the conversations held in it. */
function RecordNode({
  record,
  time,
  sessions,
  render,
  folder,
  open,
  onToggle,
}: {
  record: LearningActivity
  time: number
  sessions: SessionSummary[]
  render?: (rows: SessionSummary[]) => ReactNode
  /** The path's folder, labelled beside its title. */
  folder?: string
  open: boolean
  onToggle: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const drawer = useSidebarDrawer()
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useMenuPopover<HTMLDivElement>(menuOpen, setMenuOpen)
  const [deleting, setDeleting] = useState(false)
  const pathname = usePathname()
  const search = useSearchParams()
  const selected = isNavigationTargetActive(record.href, pathname, new URLSearchParams(search.toString()))
  const Icon = learningSurface(record.kind).icon
  const questions = record.children ?? []
  const expandable = questions.length > 0 || (sessions.length > 0 && Boolean(render))
  const expanded = expandable && open
  const writingTaskId = record.kind === 'writing' ? record.key.split(':').pop() ?? null : null
  const toggleLabel = questions.length
    ? t(expanded ? 'navigation.hidePracticeQuestions' : 'navigation.showPracticeQuestions', {
        count: questions.length,
      })
    : t(expanded ? 'navigation.hideRecordChats' : 'navigation.showRecordChats', {
        count: sessions.length,
      })
  return (
    <div className="dt-record-node">
      <div className={`dt-record-node-row relative ${selected ? 'is-active' : ''} ${expanded ? 'is-open' : ''}`}>
        {expandable ? (
          <button
            type="button"
            className="dt-record-toggle"
            aria-expanded={expanded}
            aria-label={toggleLabel}
            onClick={() => onToggle(!expanded)}
          >
            <Icon size={16} strokeWidth={1.6} className="dt-record-glyph" />
            <ChevronRight size={14} strokeWidth={2} className="dt-record-caret" />
          </button>
        ) : (
          <span className="dt-record-toggle is-static" aria-hidden>
            <Icon size={16} strokeWidth={1.6} className="dt-record-glyph" />
          </span>
        )}
        <Link
          href={record.href}
          prefetch={false}
          aria-current={selected ? 'page' : undefined}
          onClick={event => {
            if (!event.metaKey && !event.ctrlKey && !event.shiftKey) drawer?.close()
          }}
          className="dt-record-node-link"
        >
          {record.languageReading ? (
            <span className="min-w-0 flex-1 py-1">
              <span className="block truncate">{record.title}</span>
              <span className="block truncate text-xs font-normal text-muted-foreground tabular-nums">
                {t('languageLearning.reading')} · {record.languageReading.article_index+1}/{record.languageReading.article_count}
                {record.languageReading.mastered_count > 0 && <>
                  <span aria-hidden> · ✓ {record.languageReading.mastered_count}</span>
                  <span className="sr-only">{t('englishReading.masteredCount',{count:record.languageReading.mastered_count})}</span>
                </>}
              </span>
            </span>
          ) : record.writingDraft ? (
            <span className="grid min-w-0 flex-1 gap-0.5 py-1">
              <span className="truncate" dir="auto">{record.title}</span>
              <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground">
                {t('languageWriting.draftWordCount', { words: record.writingDraft.wordCount })}
                <span aria-hidden>·</span>
                <RecordTime seconds={record.writingDraft.editedAt} />
              </span>
            </span>
          ) : <span className="min-w-0 flex-1 truncate">{record.title}</span>}
          {folder && (
            <span className="dt-record-folder-tag" title={folder}>
              {folder}
            </span>
          )}
          {questions.length > 0 && !expanded && (
            <span className="dt-record-chat-count" title={t('navigation.practiceQuestions', { count: questions.length })}>
              <ClipboardList size={11} strokeWidth={1.8} aria-hidden />
              {questions.length}
            </span>
          )}
          {expandable && !expanded && questions.length === 0 && (
            <span className="dt-record-chat-count" title={t('navigation.recordChats', { count: sessions.length })}>
              <MessageCircle size={11} strokeWidth={1.8} aria-hidden />
              {sessions.length}
            </span>
          )}
          {!record.writingDraft && <RecordTime seconds={time} />}
        </Link>
        {writingTaskId && (
          <div ref={menuRef} className="relative me-1 shrink-0">
            <button type="button" className="dt-nav-icon" aria-label={t('More actions')} aria-haspopup="menu" aria-expanded={menuOpen}
              onClick={() => setMenuOpen(value => !value)}>
              <MoreHorizontal size={15} strokeWidth={1.8} aria-hidden />
            </button>
            {menuOpen && (
              <div role="menu" className="absolute end-0 top-full z-50 mt-1 min-w-36 rounded-xl border border-border bg-popover p-1 text-popover-foreground shadow-xl">
                <button type="button" role="menuitem" disabled={deleting} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-destructive hover:bg-destructive/10"
                  onClick={async () => {
                    if (!window.confirm(t('Delete “{{name}}”?', { name: record.title }))) return
                    setDeleting(true)
                    const url = new URL(record.href, window.location.origin)
                    const workspaceId = workspaceIdOf(url.searchParams) ?? activeWorkspaceId()
                    try {
                      await removeWritingTask(workspaceId, writingTaskId)
                      setMenuOpen(false)
                      notifySessionsChanged()
                      if (selected) window.location.assign(scopedUrl('/learning/language', workspaceId))
                      drawer?.close()
                    } catch {
                      notify(t('languageWriting.actionError'), { tone: 'error' })
                    } finally {
                      setDeleting(false)
                    }
                  }}>
                  <Trash2 size={14} aria-hidden />{t('Delete permanently')}
                </button>
              </div>
            )}
          </div>
        )}
      </div>
      {expanded && (
        <div className="dt-record-children">
          {questions.map(question => (
            <PracticeQuestionNode key={question.key} question={question} />
          ))}
          {render && sessions.length > 0 && render(sessions)}
        </div>
      )}
    </div>
  )
}

/** One question of a collapsed practice set, linking to its own practice turn. */
function PracticeQuestionNode({ question }: { question: LearningActivity }) {
  const drawer = useSidebarDrawer()
  const pathname = usePathname()
  const search = useSearchParams()
  const selected = isNavigationTargetActive(
    question.href,
    pathname,
    new URLSearchParams(search.toString())
  )
  return (
    <Link
      href={question.href}
      prefetch={false}
      aria-current={selected ? 'page' : undefined}
      onClick={event => {
        if (!event.metaKey && !event.ctrlKey && !event.shiftKey) drawer?.close()
      }}
      className={`dt-record-question ${selected ? 'is-active' : ''}`}
    >
      <span className="min-w-0 flex-1 truncate">{question.title}</span>
      <RecordTime seconds={question.updatedAt} />
    </Link>
  )
}
