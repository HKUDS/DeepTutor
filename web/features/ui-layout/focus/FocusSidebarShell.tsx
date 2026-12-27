'use client'

import dynamic from 'next/dynamic'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type MouseEvent } from 'react'
import { ChevronsLeft, ChevronsRight, Search, SquarePen } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useSidebarDrawer } from '@/components/layout/AppShell'
import { useShelves } from '@/components/sidebar/PageBar'
import { RecordHeader, useRecordView } from '@/components/sidebar/RecordList'
import { WorkspaceMenu } from '@/components/sidebar/WorkspaceMenu'
import type { PageSection } from '@/components/sidebar/page-sections'
import { useAppShell } from '@/context/AppShellContext'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import { useChatWorkspaces } from '@/hooks/useChatWorkspaces'
import { useDevice } from '@/hooks/useDevice'
import { useSidebarResize } from '@/hooks/useSidebarResize'
import { isNoteSession } from '@/lib/mastery-session'
import { isPageCovered } from '@/lib/page-cover'
import type { SessionSummary } from '@/lib/session-api'
import { SHORTCUTS, matchesShortcut, type Shortcut } from '@/lib/shortcuts'
import { activeWorkspaceId, navigateTask } from '@/lib/workspace-scope'
import Tooltip from '@/shared/ui/Tooltip'
import type { SidebarShellProps } from '../types'
import { FocusAccountMenu } from './FocusAccountMenu'
import { mainPlaces, placeOf } from './places'

const OrganizedSessionList = dynamic(() => import('@/components/sessions/OrganizedSessionList'), {
  ssr: false,
  loading: () => <ListSkeleton />,
})
const CommandPalette = dynamic(
  () => import('@/components/sidebar/CommandPalette').then(module => module.CommandPalette),
  { ssr: false }
)

function ListSkeleton() {
  return (
    <div aria-busy="true" className="space-y-2.5 px-3 py-2">
      {[72, 88, 60, 80].map(width => (
        <div key={width} className="h-3 animate-pulse rounded bg-muted" style={{ width: `${width}%` }} />
      ))}
    </div>
  )
}

/**
 * The last list each workspace showed. The two route groups each mount a
 * sidebar of their own, so without it every move between them (学习 to 资料)
 * blanked the conversations and drew a skeleton while the same list reloaded.
 */
const lastSessions: { workspace: string; rows: SessionSummary[] } = { workspace: '', rows: [] }

function useSteadySessions(sessions: SessionSummary[], loading: boolean): SessionSummary[] {
  const workspace = activeWorkspaceId() || ''
  useEffect(() => {
    if (loading || !sessions.length) return
    lastSessions.workspace = workspace
    lastSessions.rows = sessions
  }, [loading, sessions, workspace])
  return !sessions.length && loading && lastSessions.workspace === workspace ? lastSessions.rows : sessions
}

/** Where the learner can go. The same rows whatever page is open. */
export function FocusSidebarShell({
  sessions = [],
  activeSessionId = null,
  liveSessionIds,
  loadingSessions = false,
  sessionsFailed = false,
  onRetrySessions,
  showSessions = false,
  onNewChat,
  onSelectSession,
  onRenameSession,
  onDeleteSession,
  onOrganizeSession,
  backgroundTasksBySession,
  onCancelBackgroundTask,
  onRetryBackgroundTask,
  onReferenceBackgroundTask,
  onOpenBackgroundTasks,
  onExpandParentSubtasks,
}: SidebarShellProps) {
  const { t } = useTranslation()
  const router = useRouter()
  const pathname = usePathname() ?? ''
  const drawer = useSidebarDrawer()
  const { sidebarCollapsed, setSidebarCollapsed } = useAppShell()
  const { isMobile } = useDevice()
  const { learningPolicy } = useAuthStatus()
  const { workspaces } = useChatWorkspaces()
  const collapsed = sidebarCollapsed && !isMobile
  const resize = useSidebarResize(collapsed || isMobile, 252, 'deeptutor.focus.sidebar-width')
  const view = useRecordView('deeptutor.navigation.chats.sort')
  const [paletteOpen, setPaletteOpen] = useState(false)

  const places = useShelves()
  const current = placeOf(pathname, places)
  const main = mainPlaces(places)
  const personal = places.find(place => place.id === 'personalization')
  const history = places
    .find(place => place.id === 'chat')
    ?.pages.find(page => page.href === '/space/chat-history')?.href
  const canChat = places.some(place => place.pages.some(page => page.href === '/chat'))

  const startNewChat = () => {
    drawer?.close()
    onNewChat?.()
    navigateTask('/chat', router.push)
  }

  // Re-bound after every render so the one listener always sees current state.
  const hotkeys = useRef<(event: KeyboardEvent) => void>(() => {})
  const onHotkey = (event: KeyboardEvent) => {
    if (isPageCovered()) return
    if (matchesShortcut(event, SHORTCUTS.search)) {
      event.preventDefault()
      setPaletteOpen(open => !open)
    } else if (canChat && matchesShortcut(event, SHORTCUTS.newChat)) {
      event.preventDefault()
      startNewChat()
    } else {
      const target = main.find((_, index) => matchesShortcut(event, SHORTCUTS.category(index)))
      if (!target) return
      event.preventDefault()
      navigateTask(target.pages[0].href, router.push)
    }
  }
  useLayoutEffect(() => {
    hotkeys.current = onHotkey
  })
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => hotkeys.current(event)
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const steady = useSteadySessions(sessions, loadingSessions)
  // Every conversation, learning ones included: "recent" means recent.
  const listed = steady.filter(
    session =>
      !session.preferences?.archived && !session.preferences?.parent_session_id && !isNoteSession(session)
  )
  const canList = showSessions && onSelectSession && onRenameSession && onDeleteSession && onOrganizeSession

  const place = (section: PageSection, shortcut?: Shortcut) => (
    <PlaceLink
      key={section.id}
      section={section}
      active={current === section.id}
      collapsed={collapsed}
      shortcut={shortcut}
    />
  )
  const newChat = canChat && (
    <Tooltip
      label={t('navigation.newChat')}
      side="right"
      shortcut={SHORTCUTS.newChat}
      as="div"
      className={collapsed ? undefined : 'min-w-0 flex-1'}
    >
      <Link
        href="/chat"
        prefetch={false}
        aria-label={t('navigation.newChat')}
        aria-current={pathname === '/chat' ? 'page' : undefined}
        onClick={(event: MouseEvent) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.button === 1) return
          event.preventDefault()
          startNewChat()
        }}
        className="dt-focus-new"
      >
        <SquarePen size={18} strokeWidth={1.6} />
        {!collapsed && <span className="truncate">{t('navigation.newChat')}</span>}
      </Link>
    </Tooltip>
  )
  return (
    <aside
      aria-label={t('navigation.categories')}
      style={{ '--sidebar-width': `${resize.width}px` } as CSSProperties}
      className={`dt-product-sidebar dt-focus-sidebar relative flex h-dvh shrink-0 flex-col bg-[var(--secondary)] ${
        collapsed ? 'dt-rail is-rail w-[60px]' : 'w-[var(--sidebar-width)] max-w-[45vw] max-md:w-[280px] max-md:max-w-[85vw]'
      }`}
    >
      <div className={collapsed ? 'dt-focus-rail-head' : 'dt-sidebar-header'}>
        <WorkspaceMenu compact={collapsed} onNavigate={() => drawer?.close()} />
        <Tooltip label={t(collapsed ? 'Expand sidebar' : 'Collapse sidebar')} side={collapsed ? 'right' : 'bottom'}>
          <button
            type="button"
            onClick={() => setSidebarCollapsed(!collapsed)}
            className="dt-nav-icon max-md:hidden"
            aria-label={t(collapsed ? 'Expand sidebar' : 'Collapse sidebar')}
          >
            {collapsed ? <ChevronsRight size={17} strokeWidth={1.6} /> : <ChevronsLeft size={17} strokeWidth={1.6} />}
          </button>
        </Tooltip>
      </div>

      <nav className="dt-focus-nav" aria-label={t('navigation.categories')}>
        {/* Search sits at the end of the new chat row; it takes a row of its
            own on the rail, or where there is no chat to start. */}
        <div className="dt-focus-start">
          {newChat}
          <Tooltip
            label={t('navigation.search')}
            side="right"
            shortcut={SHORTCUTS.search}
            as="div"
            className={collapsed || canChat ? undefined : 'min-w-0 flex-1'}
          >
            <button
              type="button"
              className={`dt-focus-place ${canChat ? 'dt-focus-find' : ''}`}
              aria-label={t('navigation.search')}
              aria-haspopup="dialog"
              onClick={() => setPaletteOpen(true)}
            >
              <Search size={18} strokeWidth={1.6} />
              {!collapsed && !canChat && <span className="truncate">{t('navigation.search')}</span>}
            </button>
          </Tooltip>
        </div>
        {main.map((section, index) => place(section, SHORTCUTS.category(index)))}
      </nav>

      <div className="dt-focus-recent">
        {!collapsed && canList && (
          <section className="dt-session-section">
            <RecordHeader
              title={t('layout.recentChats')}
              view={view}
              searchLabel={t('navigation.searchChats')}
              allHref={history}
            />
            {loadingSessions && !steady.length ? (
              <ListSkeleton />
            ) : (
              <OrganizedSessionList
                sessions={listed}
                workspaces={workspaces}
                timeline={view}
                activeSessionId={activeSessionId}
                liveSessionIds={liveSessionIds}
                onSelect={sessionId => {
                  drawer?.close()
                  return onSelectSession(sessionId)
                }}
                onRename={onRenameSession}
                onDelete={onDeleteSession}
                onOrganize={onOrganizeSession}
                backgroundTasksBySession={backgroundTasksBySession}
                onCancelBackgroundTask={onCancelBackgroundTask}
                onRetryBackgroundTask={onRetryBackgroundTask}
                onReferenceBackgroundTask={onReferenceBackgroundTask}
                onOpenBackgroundTasks={onOpenBackgroundTasks}
                onExpandParentSubtasks={onExpandParentSubtasks}
              />
            )}
          </section>
        )}
      </div>

      <div className="dt-focus-foot">
        <FocusAccountMenu collapsed={collapsed} personal={personal} />
      </div>

      {!isMobile && !collapsed && (
        <div
          role="separator"
          aria-label={t('Resize sidebar')}
          aria-orientation="vertical"
          aria-valuemin={resize.min}
          aria-valuemax={resize.max}
          aria-valuenow={resize.width}
          tabIndex={0}
          {...resize.handleProps}
          className="group/resize absolute inset-y-0 -right-1 z-30 w-2 touch-none cursor-col-resize outline-none max-md:hidden"
        >
          <div
            className={`mx-auto h-full w-0.5 transition-colors group-hover/resize:bg-[var(--ring)] group-focus-visible/resize:bg-[var(--ring)] ${resize.resizing ? 'bg-[var(--ring)]' : 'bg-transparent'}`}
          />
        </div>
      )}
      {paletteOpen && (
        <CommandPalette
          open
          onClose={() => setPaletteOpen(false)}
          categories={[...main, ...(personal ? [personal] : [])].map(section => ({
            id: section.id,
            label: section.label,
            icon: section.icon,
            href: section.pages[0].href,
          }))}
          allowedSurfaces={learningPolicy?.allowedSurfaces ?? null}
          sessions={steady}
          sessionsLoading={loadingSessions}
          sessionsFailed={sessionsFailed}
          onRetrySessions={onRetrySessions}
          onSelectSession={onSelectSession}
          onNewChat={startNewChat}
        />
      )}
    </aside>
  )
}

function PlaceLink({
  section,
  active,
  collapsed,
  shortcut,
}: {
  section: PageSection
  active: boolean
  collapsed: boolean
  shortcut?: Shortcut
}) {
  const router = useRouter()
  const drawer = useSidebarDrawer()
  const href = section.pages[0].href
  return (
    <Tooltip label={section.label} side="right" shortcut={shortcut} suppressed={!collapsed && !shortcut} as="div">
      <Link
        href={href}
        // Fetched when the pointer arrives, so the click itself is instant
        // without every page paying for all of them up front.
        prefetch={false}
        onPointerEnter={() => router.prefetch(href)}
        aria-label={section.label}
        aria-current={active ? 'page' : undefined}
        onClick={event => {
          if (!event.metaKey && !event.ctrlKey && !event.shiftKey) drawer?.close()
        }}
        className="dt-focus-place"
      >
        <section.icon size={18} strokeWidth={1.6} />
        {!collapsed && <span className="truncate">{section.label}</span>}
      </Link>
    </Tooltip>
  )
}
