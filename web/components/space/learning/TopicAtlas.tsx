'use client'

import { pageGridClass } from '@/components/layout/FeaturePage'
import {
  LearningShell,
  LearningEmptyState,
  LearningErrorState,
  LearningSkeleton,
} from '@/components/learning/LearningShell'

import Link from 'next/link'
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowRight,
  ChevronRight,
  Compass,
  Folder,
  FolderPlus,
  Inbox,
  MoreHorizontal,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
} from 'lucide-react'

import { deleteMasteryFolder, type MasteryFolder, type MasteryTopic } from '@/lib/learning-api'
import { groupByFolder, topicFolders, type FolderGroup, type FolderRef } from '@/lib/mastery-folders'
import { browserStorage } from '@/shared/storage'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import {
  masteryOpeningScope,
  masteryOpeningMessage,
  masterySessionRoute,
} from '@/lib/mastery-mode'
import { setPendingPrompt } from '@/lib/pending-prompt'

import { libraryItemKey } from '@/lib/learning-library'
import { collectionOverview, emptySummary } from '@/lib/mastery-collection'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { CollectionReview, CollectionStats } from './CollectionReview'
import { ConfirmDialog } from './ConfirmDialog'
import { topicDisplayName } from './format'
import { FolderNameDialog, MoveToFolderDialog } from './MasteryFolderDialogs'
import { TopicFilterBar, visibleTopics, type TopicFilters } from './TopicFilters'
import { TopicPin } from './TopicPin'
import { TopicMapCard } from './TopicMapCard'

const COLLAPSED_KEY = 'deeptutor.mastery.folders.collapsed'
const UNCATEGORIZED_KEY = '__uncategorized__'

type FolderAction =
  | { kind: 'create' }
  | { kind: 'rename'; folder: MasteryFolder }
  | { kind: 'delete'; folder: MasteryFolder }
  | { kind: 'move'; topic: MasteryTopic }

function readCollapsed(): Record<string, boolean> {
  try {
    return JSON.parse(browserStorage.readRaw('local', COLLAPSED_KEY) ?? '{}') as Record<string, boolean>
  } catch {
    return {}
  }
}

export function TopicAtlas({
  topics,
  onPinned,
  folders = [],
  loading,
  error,
  onCreate,
  onRetry,
  onFoldersChanged,
}: {
  topics: MasteryTopic[]
  onPinned?: (topic: MasteryTopic, pinned: boolean) => void
  /** Every folder, empty ones included; the atlas groups paths by them. */
  folders?: MasteryFolder[]
  loading: boolean
  error: string | null
  /** `folderId` is the folder the learner started from, "" for none. */
  onCreate: (trigger: HTMLButtonElement, folderId?: string) => void
  onRetry: () => void
  /** A folder or a path's filing changed; reload what the atlas shows. */
  onFoldersChanged?: () => void
}) {
  const { t } = useTranslation()
  const [filters, setFilters] = useState<TopicFilters>({ query: '', status: 'all', order: 'updated' })
  const [filteredCollapsed, setFilteredCollapsed] = useState<Record<string, boolean>>({})
  const [action, setAction] = useState<FolderAction | null>(null)
  const [showAll, setShowAll] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [actionError, setActionError] = useState('')
  const actionTriggerRef = useRef<HTMLElement | null>(null)
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({})
  useLayoutEffect(() => {
    // Restore which folders were left collapsed before paint, without a mismatch.
    setCollapsed(readCollapsed())
  }, [])
  const toggleFolder = (key: string, open: boolean) =>
    setCollapsed(previous => {
      const value = { ...previous, [key]: !open }
      browserStorage.writeRaw('local', COLLAPSED_KEY, JSON.stringify(value))
      return value
    })
  const startAction = (next: FolderAction, trigger: HTMLElement) => {
    actionTriggerRef.current = trigger
    setActionError('')
    setAction(next)
  }
  const changed = () => {
    setAction(null)
    onFoldersChanged?.()
  }
  const removeFolder = async (folder: MasteryFolder) => {
    setDeleting(true)
    try {
      await deleteMasteryFolder(folder.folder_id)
      changed()
    } catch (reason) {
      setAction(null)
      setActionError(reason instanceof Error ? reason.message : t('Could not save.'))
    } finally {
      setDeleting(false)
    }
  }
  const activeTopics = topics.filter(topic => topic.metadata.status === 'active')
  const archivedTopics = topics.filter(topic => topic.metadata.status === 'archived')
  const overview = collectionOverview(topics, activeWorkspaceId())
  const { due: dueCount, queue: dueTopics } = overview.all
  const firstDueTopic = dueTopics[0]?.topic
  const folderRefs = new Map<string, FolderRef>(
    folders.map(folder => [folder.folder_id, { id: folder.folder_id, name: folder.name }])
  )
  const foldersById = new Map(folders.map(folder => [folder.folder_id, folder]))
  const filtered = !!filters.query.trim() || filters.status !== 'all'
  const visible = visibleTopics(activeTopics, filters, t)
  // Without any folder the atlas stays one grid; with one, every path is
  // listed in each selected folder. The flat view still uses each topic once.
  const groups =
    folders.length > 0 && !showAll
      ? groupByFolder(
          visible,
          topic => topicFolders(topic).flatMap(folder => folderRefs.get(folder.id) ?? []),
          filtered ? [] : [...folderRefs.values()]
        )
      : null
  const card = (topic: MasteryTopic) => (
    <TopicMapCard
      key={libraryItemKey(topic, topic.path_id)}
      pin={onPinned && <TopicPin topic={topic} onPinned={onPinned} onError={setActionError} />}
      topic={topic}
      onMove={folders.length ? trigger => startAction({ kind: 'move', topic }, trigger) : undefined}
      onChanged={changed}
    />
  )

  return (
    <LearningShell
      className="mastery-shell"
      title={t('Mastery Path')}
      subtitle={t(
        "Work through each topic's knowledge points, then pick up any session where you left off."
      )}
      action={
        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={event => startAction({ kind: 'create' }, event.currentTarget)}
            className="inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-xl border border-[var(--border)] px-4 text-sm font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
          >
            <FolderPlus className="h-4 w-4" />
            {t('New folder')}
          </button>
          <button
            type="button"
            onClick={event => onCreate(event.currentTarget)}
            className="inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-xl bg-[var(--primary)] px-5 text-sm font-medium text-[var(--primary-foreground)]  transition hover:opacity-90 focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
          >
            <Plus className="h-4 w-4" />
            {t('New topic')}
          </button>
        </div>
      }
    >
      {!loading && !error && folders.length > 0 && (
        <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2">
          <span className="text-sm font-medium">{t('collectionReview.all')}</span>
          <CollectionStats summary={overview.all} />
        </div>
      )}
      {dueCount > 0 && (
        <section className="mt-8 flex flex-col gap-3 rounded-lg border border-[var(--border)] bg-[var(--muted-foreground)]/[0.07] px-4 py-3.5 text-sm text-[var(--foreground)] sm:flex-row sm:items-center">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--muted-foreground)]/15 text-[var(--muted-foreground)]">
            <Sparkles className="h-4 w-4" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="font-medium">
              {t('{{beacons}} reviews are due across {{count}} topics', {
                beacons: dueCount,
                count: dueTopics.length,
              })}
            </div>
            <div className="mt-0.5 text-xs text-[var(--muted-foreground)]">
              {t('Open their maps for a short review without losing your main route.')}
            </div>
          </div>
          {firstDueTopic && (
            <Link
              // Straight into a review session: "start review" that lands on
              // a dashboard makes the learner find the door twice, and a
              // review sitting is a different kind of conversation from the
              // study one the dashboard's own button opens.
              onClick={() =>
                setPendingPrompt(
                  masteryOpeningMessage('review', t, {
                    dueTitles: dueTopics[0].reviews
                      .slice(0, 5)
                      .map(review => review.knowledge_point_name),
                  }),
                  masteryOpeningScope(firstDueTopic.path_id, "review", firstDueTopic.content_workspace_id ?? "")
                )
              }
              href={masterySessionRoute(firstDueTopic.path_id, 'review', firstDueTopic.content_workspace_id ?? '')}
              className="inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[var(--primary)] px-3.5 text-xs font-semibold text-white transition hover:opacity-90 focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--primary)] focus-visible:ring-offset-2 "
            >
              {t('Start review')}: {topicDisplayName(firstDueTopic, t)}
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          )}
        </section>
      )}

      {!loading && folders.length > 0 && (
        <div className="mt-5 inline-flex rounded-xl bg-[var(--muted)] p-1 text-sm">
          {[false, true].map(flat => (
            <button
              key={String(flat)}
              type="button"
              aria-pressed={showAll === flat}
              onClick={() => setShowAll(flat)}
              className="rounded-lg px-3 py-1.5 text-[var(--muted-foreground)] aria-pressed:bg-[var(--card)] aria-pressed:text-[var(--foreground)] aria-pressed:shadow-sm"
            >
              {flat ? t('All topics') : t('Folders')}
            </button>
          ))}
        </div>
      )}

      {error && <LearningErrorState message={error} onRetry={onRetry} />}
      {actionError && (
        <p role="alert" className="mt-6 text-xs text-red-600">
          {actionError}
        </p>
      )}
      {!loading && activeTopics.length > 0 && (
        <TopicFilterBar
          filters={filters}
          onChange={next => {
            setFilters(next)
            setFilteredCollapsed({})
          }}
        />
      )}
      {loading ? (
        <LearningSkeleton count={6} />
      ) : filtered && activeTopics.length > 0 && !visible.length ? (
        <div className="mt-8 text-center text-sm text-[var(--muted-foreground)]">
          <p role="status">{t('No matching topics')}</p>
          <button
            type="button"
            onClick={() => setFilters({ ...filters, query: '', status: 'all' })}
            className="mt-2 font-medium text-[var(--primary)] hover:underline"
          >
            {t('Clear filters')}
          </button>
        </div>
      ) : groups ? (
        <div aria-label={t('Active learning topics')} role="region" className="mt-9 flex flex-col gap-7">
          {groups.map(group => {
            const key = group.id || UNCATEGORIZED_KEY
            const folder = foldersById.get(group.id)
            const summary = overview.folders.get(group.id) ?? emptySummary()
            return (
              <FolderSection
                key={key}
                group={group}
                name={folder ? folder.name : t('Uncategorized')}
                open={!(filtered ? filteredCollapsed : collapsed)[key]}
                onToggle={open => {
                  if (filtered) setFilteredCollapsed(previous => ({ ...previous, [key]: !open }))
                  else toggleFolder(key, open)
                }}
                renderCard={card}
                overview={folder && (
                  <div className="mt-1 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 pl-6">
                    <CollectionStats summary={summary} />
                    {summary.due > 0 && <CollectionReview folderId={folder.folder_id} name={folder.name} />}
                  </div>
                )}
                menu={
                  folder && (
                    <FolderMenu
                      name={folder.name}
                      onNewTopic={trigger => onCreate(trigger, folder.folder_id)}
                      onRename={trigger => startAction({ kind: 'rename', folder }, trigger)}
                      onDelete={trigger => startAction({ kind: 'delete', folder }, trigger)}
                    />
                  )
                }
              />
            )
          })}
        </div>
      ) : visible.length > 0 ? (
        <section
          aria-label={t('Active learning topics')}
          className={`mt-9 ${pageGridClass(3)}`}
        >
          {visible.map(card)}
        </section>
      ) : !error && archivedTopics.length === 0 ? (
        <LearningEmptyState
          icon={<Compass size={28} />}
          title={t('Your atlas is still uncharted')}
          description={t(
            'Tell DeepTutor what you want to learn, mix in your books, notes, and knowledge bases, and it will draft the first outline.'
          )}
          action={
            <button
              type="button"
              onClick={event => onCreate(event.currentTarget)}
              className="inline-flex h-9 items-center gap-2 rounded-lg bg-[var(--primary)] px-4 text-sm text-[var(--primary-foreground)]"
            >
              <Plus size={14} />
              {t('Chart the first map')}
            </button>
          }
        />
      ) : null}
      {!loading && archivedTopics.length > 0 && (
        <details className="mt-8 border-t border-[var(--border)] pt-4">
          <summary className="cursor-pointer text-sm font-medium text-[var(--muted-foreground)]">
            {t('Archived topics')} ({archivedTopics.length})
          </summary>
          <div className={`mt-3 ${pageGridClass(3)}`}>{archivedTopics.map(card)}</div>
        </details>
      )}
      {(action?.kind === 'create' || action?.kind === 'rename') && (
        <FolderNameDialog
          folder={action.kind === 'rename' ? action.folder : undefined}
          returnFocusRef={actionTriggerRef}
          onClose={() => setAction(null)}
          onSaved={changed}
        />
      )}
      {action?.kind === 'delete' && (
        <ConfirmDialog
          title={t('Delete folder “{{name}}”?', { name: action.folder.name })}
          description={t(
            'Only this folder is removed. Paths keep their other folders, conversations and progress.'
          )}
          confirmLabel={t('Delete folder')}
          cancelLabel={t('Cancel')}
          destructive
          busy={deleting}
          returnFocusRef={actionTriggerRef}
          onConfirm={() => void removeFolder(action.folder)}
          onClose={() => setAction(null)}
        />
      )}
      {action?.kind === 'move' && (
        <MoveToFolderDialog
          topic={action.topic}
          folders={folders}
          returnFocusRef={actionTriggerRef}
          onClose={() => setAction(null)}
          onMoved={changed}
        />
      )}
    </LearningShell>
  )
}

/** One folder of the atlas: a disclosure heading over its paths. */
function FolderSection({
  group,
  name,
  open,
  onToggle,
  renderCard,
  overview,
  menu,
}: {
  group: FolderGroup<MasteryTopic>
  name: string
  open: boolean
  onToggle: (open: boolean) => void
  renderCard: (topic: MasteryTopic) => ReactNode
  overview?: ReactNode
  menu?: ReactNode
}) {
  const { t } = useTranslation()
  const contentId = useId()
  const Icon = group.id ? Folder : Inbox
  return (
    <section aria-label={name}>
      <div className="flex items-center gap-1">
        <h2 className="min-w-0">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={contentId}
            onClick={() => onToggle(!open)}
            className="inline-flex max-w-full items-center gap-2 rounded-lg py-1 pr-2 text-sm font-medium text-[var(--foreground)] transition hover:text-[var(--primary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            <ChevronRight
              className={`h-4 w-4 shrink-0 text-[var(--muted-foreground)] transition-transform ${open ? 'rotate-90' : ''}`}
            />
            <Icon className="h-4 w-4 shrink-0 text-[var(--muted-foreground)]" />
            <span className="truncate">{name}</span>
            <span className="text-xs font-normal tabular-nums text-[var(--muted-foreground)]">
              {group.items.length}
            </span>
          </button>
        </h2>
        {menu}
      </div>
      {overview}
      {open && (
        <div id={contentId}>
          {group.items.length > 0 ? (
            <div className={`mt-3 ${pageGridClass(3)}`}>{group.items.map(renderCard)}</div>
          ) : (
            <p className="mt-1.5 pl-12 text-xs text-[var(--muted-foreground)]">
              {t('No paths in this folder yet.')}
            </p>
          )}
        </div>
      )}
    </section>
  )
}

/** A folder's own actions, behind its kebab. */
function FolderMenu({
  name,
  onNewTopic,
  onRename,
  onDelete,
}: {
  name: string
  onNewTopic: (trigger: HTMLButtonElement) => void
  onRename: (trigger: HTMLButtonElement) => void
  onDelete: (trigger: HTMLButtonElement) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const choose = (run: (trigger: HTMLButtonElement) => void) => () => {
    setOpen(false)
    if (triggerRef.current) run(triggerRef.current)
  }
  const item =
    'flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--accent)] focus:bg-[var(--accent)] focus:outline-none'
  return (
    <div ref={rootRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-label={t('Folder actions: {{name}}', { name })}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(value => !value)}
        className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
      >
        <MoreHorizontal className="h-4 w-4" />
      </button>
      {open && (
        <div
          role="menu"
          aria-label={t('Folder actions: {{name}}', { name })}
          className="absolute left-0 z-20 mt-1 w-52 rounded-xl border border-[var(--border)] bg-[var(--popover)] p-1.5 text-xs shadow-xl"
        >
          <button type="button" role="menuitem" onClick={choose(onNewTopic)} className={item}>
            <Plus className="h-3.5 w-3.5" /> {t('New topic in this folder')}
          </button>
          <button type="button" role="menuitem" onClick={choose(onRename)} className={item}>
            <Pencil className="h-3.5 w-3.5" /> {t('Rename')}
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={choose(onDelete)}
            className={`${item} text-red-600 hover:bg-red-500/10`}
          >
            <Trash2 className="h-3.5 w-3.5" /> {t('Delete folder')}
          </button>
        </div>
      )}
    </div>
  )
}
