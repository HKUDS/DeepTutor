"use client";

import Tooltip from "@/shared/ui/Tooltip";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ChevronDown,
  ChevronRight,
  MessageCircle,
  MessagesSquare,
  MoreHorizontal,
  Unlink,
  Pin,
  RotateCcw,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  deriveSessionMark,
  sessionKindOf,
  SessionAvatar,
} from "@/components/sidebar/SessionAvatar";
import { LearningShelfIcon, ResourcesShelfIcon } from "@/components/sidebar/ShelfIcons";
import { useUiLayout } from "@/hooks/useUiLayout";
import { sessionPlace } from "@/lib/navigation";
import { useTaskBoard } from "@/lib/task-board-store";
import { sessionTaskColor, sessionTaskLinks, setTaskStatusLink } from "@/lib/task-board-api";
import { notify } from "@/lib/notifications";
import { useUnreadSessions } from "@/lib/session-unread";
import type { ChatWorkspaceRegistration } from "@/lib/workspaces-api";
import type { MasteryTopicLabel } from "@/lib/learning-api";
import type { ReadingCollectionLabel } from "@/lib/reading-workspace-api";
import type {
  ParallelTaskOverview,
  SessionOrganizationPatch,
  SessionSummary,
} from "@/lib/session-api";
import {
  backgroundStageLabel,
  backgroundStatusLabel,
} from "@/components/chat/home/background-task-labels";
import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";
import { sessionWorkspaceId } from "@/lib/session-api";
import { organizeSessionTree } from "@/lib/session-organization";
import { formatRelativeTime } from "@/lib/relative-time";
import { matches } from "@/components/sidebar/NavigationPrimitives";
import {
  RecordGroups,
  RecordTime,
  type RecordView,
} from "@/components/sidebar/RecordList";
import {
  displaySessionTitle,
  isPlaceholderSessionTitle,
} from "@/lib/session-title";
import { useDragSort } from "@/hooks/useDragSort";
import { placeMenu, type FloatingMenuPosition } from "@/lib/floating-menu";
import {
  SESSION_MENU_SURFACE,
  SESSION_MENU_WIDTH,
  SessionActionsMenuItems,
  SessionMenuDivider,
  SessionMenuItem,
} from "@/components/sessions/SessionActionsMenu";
import {
  buildSidebarEntries,
  type SidebarGroupEntry,
} from "@/lib/sidebar-entries";
import {
  readCollapsedGroups,
  writeCollapsedGroups,
} from "@/lib/sidebar-layout";

/** The same icons and names the focus sidebar gives these places. */
const PLACES = {
  chat: { icon: MessageCircle, label: "navigation.chat" },
  learning: { icon: LearningShelfIcon, label: "navigation.learning" },
  resources: { icon: ResourcesShelfIcon, label: "navigation.resources" },
} as const;

interface OrganizedSessionListProps {
  sessions: SessionSummary[];
  /**
   * Workspaces a conversation can be filed into from its row menu. Omit where
   * there is nothing to move between (the space history) and
   * the menu keeps the block out.
   */
  workspaces?: ChatWorkspaceRegistration[];
  /** Fold every conversation under one "Recent" heading. */
  recents?: boolean;
  /**
   * The sidebar's record view: conversations by day, in the chosen order,
   * filtered by its search — the same shape as the learning and partner
   * records. Hand ordering and groups do not apply there.
   */
  timeline?: RecordView;
  /** Show each row's last activity, as the record lists do, without grouping by day. */
  times?: boolean;
  /** Topics whose study conversations get their own group. Omit for none. */
  masteryTopics?: MasteryTopicLabel[];
  /** Collections whose reading conversations get their own group. */
  readingCollections?: ReadingCollectionLabel[];
  activeSessionId: string | null;
  /**
   * Conversations the caller is streaming right now. They sort above the rest
   * (see ``organizeSessionTree``) — this list is only refetched when a turn
   * ends, so without it the conversation you are waiting on can sit halfway
   * down under a timestamp from last week.
   */
  liveSessionIds?: ReadonlySet<string>;
  emptyLabel?: string;
  nested?: boolean;
  onSelect: (sessionId: string) => void | Promise<void>;
  onRename: (sessionId: string, title: string) => void | Promise<void>;
  onDelete: (sessionId: string) => void | Promise<void>;
  onOrganize: (
    sessionId: string,
    patch: SessionOrganizationPatch,
  ) => void | Promise<void>;
  /** Parent-keyed background task overviews displayed in a collapsible Subtasks submenu. */
  backgroundTasksBySession?: Record<string, ParallelTaskOverview>;
  onCancelBackgroundTask?: (parentSessionId: string, childSessionId: string) => void | Promise<void>;
  onRetryBackgroundTask?: (parentSessionId: string, childSessionId: string) => void | Promise<void>;
  onReferenceBackgroundTask?: (parentSessionId: string, summary: string) => void | Promise<void>;
  onOpenBackgroundTasks?: (parentSessionId: string) => void | Promise<void>;
  onExpandParentSubtasks?: (parentSessionId: string) => void | Promise<void>;
  /**
   * Hand-arranged order of the top-level entries — conversation ids and group
   * ids in one list. Needed here as well as at the caller because
   * ``organizeSessionTree`` sorts roots by pin, activity and recency; without
   * it a dragged entry would snap back on the next render.
   */
  manualOrder?: readonly string[];
  /** Enables dragging the top-level entries; receives their new order. */
  onReorder?: (entryIds: string[]) => void;
  /** Drops the hand-arranged order and returns the list to recency. */
  onResetOrder?: () => void;
  /** The scrolling ancestor, so a drag can reach rows past the fold. */
  scrollRef?: React.RefObject<HTMLElement | null>;
}


export default function OrganizedSessionList({
  sessions,
  workspaces = [],
  recents = false,
  timeline,
  times = false,
  masteryTopics = [],
  readingCollections = [],
  activeSessionId,
  liveSessionIds,
  emptyLabel,
  nested = true,
  onSelect,
  onRename,
  onDelete,
  onOrganize,
  backgroundTasksBySession,
  onCancelBackgroundTask,
  onRetryBackgroundTask,
  onReferenceBackgroundTask,
  onOpenBackgroundTasks,
  onExpandParentSubtasks,
  manualOrder,
  onReorder,
  onResetOrder,
  scrollRef,
}: OrganizedSessionListProps) {
  // Reads the set; `SessionList` owns keeping it current.
  const unread = useUnreadSessions();
  const { t, i18n } = useTranslation();
  const { board: taskBoard } = useTaskBoard();
  // Only this layout lists every place's conversations together.
  const showPlaces = useUiLayout() === "focus" && Boolean(timeline);
  // Backend writes the English sentinel "New conversation" until the LLM
  // title lands; mirror SessionList by showing a localized, breathing label.
  const placeholderLabel = t("New chat");
  const [workspaceMoveError, setWorkspaceMoveError] = useState("");
  const [movingWorkspace, setMovingWorkspace] = useState(false);
  const [groupLimits, setGroupLimits] = useState<Record<string, number>>({});
  const moveToWorkspace = async (sessionId: string, workspaceId: string | null) => {
    if (movingWorkspace) return;
    setMovingWorkspace(true);
    setWorkspaceMoveError("");
    try {
      await onOrganize(sessionId, { workspace_id: workspaceId });
    } catch (err) {
      setWorkspaceMoveError(err instanceof Error ? err.message : String(err));
    } finally {
      setMovingWorkspace(false);
    }
  };
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [menuPosition, setMenuPosition] = useState<FloatingMenuPosition | null>(
    null,
  );
  const [collapsedParents, setCollapsedParents] = useState<Set<string>>(
    new Set(),
  );
  const [collapsedSubtasks, setCollapsedSubtasks] = useState<Set<string>>(
    new Set(),
  );
  const [expandedSubtasks, setExpandedSubtasks] = useState<Set<string>>(
    new Set(),
  );
  const [pendingTaskIds, setPendingTaskIds] = useState<Set<string>>(new Set());
  const menuRootRef = useRef<HTMLDivElement>(null);
  const menuAnchorRef = useRef<HTMLButtonElement | null>(null);

  const { roots, childrenByParent } = useMemo(
    () => organizeSessionTree(sessions, nested, liveSessionIds),
    [liveSessionIds, nested, sessions],
  );

  // Whether to reserve the disclosure column at all.
  //
  // Every row used to hold 18px open for a caret that only a conversation with
  // tutor threads under it ever draws — and the sidebar is handed its list with
  // those threads already filtered out, so there the column could never be
  // filled: every dot and every title sat a fifth of the panel's width in for
  // nothing. It is reserved when this particular list has something expandable
  // in it, which keeps titles aligned on the surfaces that do (the history console) and hands the sidebar its left edge back.
  const hasAnySubtasks = useMemo(() => {
    if (!backgroundTasksBySession) return false;
    return Object.values(backgroundTasksBySession).some(
      (overview) => overview && overview.tasks.length > 0,
    );
  }, [backgroundTasksBySession]);
  const hasThreads = childrenByParent.size > 0 || hasAnySubtasks;

  /* One list, conversations and groups at the same level.
   *
   * A mastery topic and a reading collection are each a single unit here, sat
   * in the slot of the newest conversation inside them, so the region reads by
   * recency all the way down whatever surface the work happened on.
   *
   * The whole list is arrangeable by hand, groups included: what sits at the
   * top of a sidebar is the learner's call, and the two kinds are peers. */
  const entries = useMemo(
    () =>
      buildSidebarEntries({
        roots,
        recents,
        masteryTopics,
        readingCollections,
        manualOrder,
      }),
    [recents, manualOrder, masteryTopics, readingCollections, roots],
  );

  const entryIds = useMemo(() => entries.map((entry) => entry.id), [entries]);
  const drag = useDragSort({
    ids: entryIds,
    disabled: !onReorder,
    onReorder: (next) => onReorder?.(next),
    scrollRef,
  });
  // One collapse set for every kind of group — topic or collection.
  // Their ids never collide, and a learner folding a group shut does not care
  // which table it came from. Persisted, so a sidebar arranged once stays
  // arranged across reloads.
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(
    new Set(),
  );
  // The ref carries the live set: two headings toggled inside one render pass
  // would otherwise both start from the same stale state and the first would
  // be lost.
  const collapsedRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    const stored = new Set(readCollapsedGroups());
    collapsedRef.current = stored;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setCollapsedGroups(stored);
  }, []);

  const toggleGroup = (groupId: string) => {
    const next = new Set(collapsedRef.current);
    if (next.has(groupId)) next.delete(groupId);
    else next.add(groupId);
    collapsedRef.current = next;
    setCollapsedGroups(next);
    writeCollapsedGroups([...next]);
  };

  useEffect(() => {
    if (!openMenuId) return;
    const closeMenu = () => {
      setOpenMenuId(null);
      setMenuPosition(null);
    };
    const close = (event: MouseEvent) => {
      const target = event.target as Node;
      if (
        !menuRootRef.current?.contains(target) &&
        !menuAnchorRef.current?.contains(target)
      ) {
        closeMenu();
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeMenu();
    };
    const closeOnViewportChange = (event: Event) => {
      const target = event.target;
      if (target instanceof Node && menuRootRef.current?.contains(target))
        return;
      closeMenu();
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", closeOnEscape);
    window.addEventListener("resize", closeMenu);
    window.addEventListener("scroll", closeOnViewportChange, true);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", closeOnEscape);
      window.removeEventListener("resize", closeMenu);
      window.removeEventListener("scroll", closeOnViewportChange, true);
    };
  }, [openMenuId]);

  const commitEdit = async () => {
    if (!editingId) return;
    const next = draftTitle.trim();
    if (next) await onRename(editingId, next);
    setEditingId(null);
    setDraftTitle("");
  };

  const toggleChildren = (sessionId: string) => {
    setCollapsedParents((previous) => {
      const next = new Set(previous);
      const willOpen = next.has(sessionId);
      if (willOpen) next.delete(sessionId);
      else next.add(sessionId);
      if (willOpen) {
        void onExpandParentSubtasks?.(sessionId);
      }
      return next;
    });
  };

  const toggleSubtasks = (sessionId: string, currentlyOpen: boolean) => {
    if (currentlyOpen) {
      setCollapsedSubtasks((previous) => new Set(previous).add(sessionId));
      setExpandedSubtasks((previous) => {
        const next = new Set(previous);
        next.delete(sessionId);
        return next;
      });
    } else {
      setExpandedSubtasks((previous) => new Set(previous).add(sessionId));
      setCollapsedSubtasks((previous) => {
        const next = new Set(previous);
        next.delete(sessionId);
        return next;
      });
      void onExpandParentSubtasks?.(sessionId);
    }
  };

  const runSidebarTaskAction = (
    taskSessionId: string,
    fn?: () => void | Promise<void>,
  ) => {
    if (!fn || pendingTaskIds.has(taskSessionId)) return;
    const result = fn();
    if (result && typeof (result as Promise<void>).finally === "function") {
      setPendingTaskIds((prev) => new Set(prev).add(taskSessionId));
      void (result as Promise<void>).finally(() => {
        setPendingTaskIds((prev) => {
          const next = new Set(prev);
          next.delete(taskSessionId);
          return next;
        });
      });
    }
  };

  const RUNNING_TASK_STATUSES = useMemo(
    () => new Set(["queued", "running", "waiting_input"]),
    [],
  );

  if (entries.length === 0) {
    return (
      <div className="px-3 py-2 text-[11px] text-[var(--muted-foreground)]/65">
        {emptyLabel ?? t("No conversations yet")}
      </div>
    );
  }

  const renderRow = (session: SessionSummary, child = false) => {
    const active = activeSessionId === session.session_id;
    const editing = editingId === session.session_id;
    const children = childrenByParent.get(session.session_id) ?? [];
    const taskOverview = child
      ? undefined
      : backgroundTasksBySession?.[session.session_id];
    const subtasks = taskOverview?.tasks ?? [];
    const hasSubtasks = subtasks.length > 0;
    const activeTaskCount = taskOverview?.active_count ?? 0;
    const taskLimit = taskOverview?.limit ?? 3;
    const hasExpandable = children.length > 0 || hasSubtasks;
    const expanded =
      hasExpandable && !collapsedParents.has(session.session_id);
    const newestTaskTime = subtasks.reduce(
      (max, item) => Math.max(max, Number(item.updated_at ?? item.created_at ?? 0)),
      0,
    );
    const staleSettled =
      activeTaskCount === 0 &&
      newestTaskTime > 0 &&
      Date.now() / 1000 - newestTaskTime > 86_400;
    const subtasksOpen =
      hasSubtasks &&
      (expandedSubtasks.has(session.session_id) ||
        (!collapsedSubtasks.has(session.session_id) && !staleSettled));
    const menuOpen = openMenuId === session.session_id;
    const pinned = Boolean(session.preferences?.pinned);
    const taskLinks = sessionTaskLinks(
      taskBoard, session.session_id, sessionWorkspaceId(session),
    );
    const place = showPlaces ? PLACES[sessionPlace(session)] : null;
    const mark = deriveSessionMark(session, liveSessionIds, unread);
    // The sidebar's records are mostly settled: there a mark appears only when
    // it has something to say, beside the time, so titles keep one left edge.
    const marked =
      !timeline ||
      mark !== "idle" ||
      Boolean(sessionTaskColor(taskBoard, session.session_id, sessionWorkspaceId(session)));
    const rowTime =
      timeline?.sort === "createdAt" ? session.created_at : session.updated_at;
    const avatar = marked ? (
      <SessionAvatar
        sessionId={session.session_id}
        workspaceId={sessionWorkspaceId(session)}
        mark={mark}
        kind={sessionKindOf(session)}
        size={child ? 11 : 12}
        active={active}
        className={active ? "" : child ? "opacity-65" : "opacity-80"}
      />
    ) : null;

    return (
      <div key={session.session_id} className="relative">
        <div
          onClick={() => void onSelect(session.session_id)}
          className={`group/session flex min-w-0 items-center gap-1.5 rounded-lg py-1.5 pr-1 transition-colors ${
            child ? "ml-4 border-l border-[var(--border)]/60 pl-2" : "pl-1.5"
          } ${
            active
              ? "bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] text-[var(--foreground)]"
              : "text-[var(--foreground)] hover:bg-background/40"
          }`}
        >
          {hasExpandable ? (
            <button
              type="button"
              data-no-drag
              onClick={(event) => {
                event.stopPropagation();
                toggleChildren(session.session_id);
              }}
              className="rounded p-0.5 hover:bg-[var(--muted)]"
              aria-label={
                expanded ? t("Hide child threads") : t("Show child threads")
              }
              aria-expanded={expanded}
            >
              <ChevronRight
                size={11}
                className={`transition-transform ${expanded ? "rotate-90" : ""}`}
              />
            </button>
          ) : hasThreads ? (
            <span className="w-3" />
          ) : null}
          {timeline ? null : avatar}
          {place ? (
            <place.icon
              size={15}
              strokeWidth={1.6}
              role="img"
              aria-label={t(place.label)}
              className="mr-0.5 shrink-0 text-[var(--muted-foreground)]"
            />
          ) : null}
          {child ? (
            <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--muted)]/70 px-1.5 py-0.5 text-[9px] font-medium text-[var(--muted-foreground)]">
              <MessagesSquare size={9} strokeWidth={1.8} />
              {t("Side chat")}
            </span>
          ) : null}
          {editing ? (
            <input
              value={draftTitle}
              autoFocus
              data-no-drag
              onChange={(event) => setDraftTitle(event.target.value)}
              onBlur={() => void commitEdit()}
              onClick={(event) => event.stopPropagation()}
              onKeyDown={(event) => {
                event.stopPropagation();
                if (event.key === "Enter") void commitEdit();
                if (event.key === "Escape") setEditingId(null);
              }}
              className="min-w-0 flex-1 rounded border border-[var(--border)] bg-[var(--background)] px-1.5 py-0.5 text-[12px] outline-none focus:border-[var(--ring)]"
            />
          ) : (
            <Tooltip
              label={`${t("Conversation")}: ${isPlaceholderSessionTitle(session.title) ? placeholderLabel : session.title}`}
              description={
                timeline
                  ? [place && t(place.label), formatRelativeTime(rowTime, i18n.language)]
                      .filter(Boolean)
                      .join(" · ")
                  : undefined
              }
              side="top"
              className="min-w-0 flex-1"
            >
              <button
                type="button"
                data-no-drag
                onClick={(event) => {
                  event.stopPropagation();
                  void onSelect(session.session_id);
                }}
                aria-current={active ? "true" : undefined}
                className={
                  isPlaceholderSessionTitle(session.title)
                    ? "dt-breathing-text min-w-0 max-w-full flex-1 truncate text-left text-[12.5px] italic text-[var(--foreground)]"
                    : "min-w-0 max-w-full flex-1 truncate text-left text-[12.5px]"
                }
              >
                {displaySessionTitle(session.title, placeholderLabel)}
              </button>
            </Tooltip>
          )}
          {pinned ? <Pin size={10} className="shrink-0 opacity-55" /> : null}
          {timeline ? avatar : null}
          {hasSubtasks && !expanded ? (
            activeTaskCount > 0 ? (
              <span
                title={t("{{count}} subtasks running", { count: activeTaskCount })}
                className="inline-flex h-[17px] shrink-0 items-center gap-1 rounded-full bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] px-1.5 text-[9.5px] font-medium tabular-nums text-[var(--primary)]"
              >
                <span className="h-[6px] w-[6px] shrink-0 animate-pulse rounded-full bg-[var(--primary)]" />
                {activeTaskCount}/{taskLimit}
              </span>
            ) : (
              <span
                title={t("{{count}} subtasks", { count: subtasks.length })}
                className="inline-flex h-[17px] shrink-0 items-center rounded-full bg-[var(--muted)]/90 px-1.5 text-[9.5px] font-medium tabular-nums text-[var(--muted-foreground)]"
              >
                {subtasks.length}
              </span>
            )
          ) : children.length > 0 && !expanded ? (
            <span className="shrink-0 rounded-full bg-[var(--muted)] px-1.5 text-[9px] tabular-nums">
              {children.length}
            </span>
          ) : null}
          {timeline || times ? (
            // The time gives way to the actions under the pointer or focus.
            <span className="relative flex h-[21px] min-w-[21px] shrink-0 items-center justify-end">
              <RecordTime
                seconds={rowTime}
                className={`dt-session-time ${menuOpen ? "invisible" : "group-hover/session:invisible group-focus-within/session:invisible"}`}
              />
              <button
                type="button"
                data-no-drag
                onClick={(event) => {
                  event.stopPropagation();
                  if (menuOpen) {
                    setOpenMenuId(null);
                    setMenuPosition(null);
                    return;
                  }
                  menuAnchorRef.current = event.currentTarget;
                  setMenuPosition(
                    placeMenu(
                      event.currentTarget.getBoundingClientRect(),
                      SESSION_MENU_WIDTH,
                    ),
                  );
                  setOpenMenuId(session.session_id);
                }}
                className={`dt-session-action absolute right-0 inline-flex h-7 w-7 items-center justify-center rounded hover:bg-[var(--muted)] ${
                  menuOpen
                    ? "opacity-100"
                    : "opacity-100 md:opacity-0 md:group-hover/session:opacity-100 md:focus:opacity-100"
                }`}
                aria-label={t("Conversation actions")}
                aria-haspopup="menu"
                aria-expanded={menuOpen}
              >
                <MoreHorizontal size={13} />
              </button>
            </span>
          ) : (
            <button
              type="button"
              data-no-drag
              onClick={(event) => {
                event.stopPropagation();
                if (menuOpen) {
                  setOpenMenuId(null);
                  setMenuPosition(null);
                  return;
                }
                menuAnchorRef.current = event.currentTarget;
                setMenuPosition(
                  placeMenu(
                    event.currentTarget.getBoundingClientRect(),
                    SESSION_MENU_WIDTH,
                  ),
                );
                setOpenMenuId(session.session_id);
              }}
              className={`dt-session-action inline-flex h-7 w-7 items-center justify-center rounded hover:bg-[var(--muted)] ${timeline ? "absolute right-0" : ""} ${
                menuOpen
                  ? "opacity-100"
                  : "opacity-100 md:opacity-0 md:group-hover/session:opacity-100 md:focus:opacity-100"
              }`}
              aria-label={t("Conversation actions")}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
            >
              <MoreHorizontal size={13} />
            </button>
          )}
        </div>

        {menuOpen && menuPosition && typeof document !== "undefined"
          ? createPortal(
              <div
                ref={menuRootRef}
                role="menu"
                style={{
                  left: menuPosition.left,
                  top: menuPosition.top,
                  maxHeight: menuPosition.maxHeight,
                  transform: menuPosition.openUpward
                    ? "translateY(-100%)"
                    : undefined,
                  transformOrigin: menuPosition.openUpward ? "bottom" : "top",
                }}
                className={SESSION_MENU_SURFACE}
              >
                <SessionActionsMenuItems
                  session={session}
                  workspaces={workspaces}
                  live={liveSessionIds?.has(session.session_id)}
                  moving={movingWorkspace}
                  renaming={editing}
                  onRename={() => {
                    setDraftTitle(session.title);
                    setEditingId(session.session_id);
                  }}
                  onOrganize={(patch) => void onOrganize(session.session_id, patch)}
                  onMoveWorkspace={(workspaceId) =>
                    void moveToWorkspace(session.session_id, workspaceId)
                  }
                  onDelete={() => void onDelete(session.session_id)}
                  onDone={() => {
                    setOpenMenuId(null);
                    setMenuPosition(null);
                  }}
                  extra={
                    taskLinks?.task_ids.length ? (
                      <SessionMenuItem
                        icon={Unlink}
                        label={t(taskLinks.status_link_enabled ? "tasks.unlinkStatus" : "tasks.linkStatus")}
                        onClick={() => {
                          void setTaskStatusLink(
                            session.session_id,
                            sessionWorkspaceId(session),
                            !taskLinks.status_link_enabled,
                          ).catch(() => notify(t("tasks.saveError"), { tone: "error" }));
                          setOpenMenuId(null);
                          setMenuPosition(null);
                        }}
                      />
                    ) : null
                  }
                  footer={
                    onResetOrder && (manualOrder?.length ?? 0) > 0 ? (
                      <>
                        <SessionMenuDivider />
                        <SessionMenuItem
                          icon={RotateCcw}
                          label={t("Reset chat order")}
                          onClick={() => {
                            setOpenMenuId(null);
                            setMenuPosition(null);
                            onResetOrder();
                          }}
                        />
                      </>
                    ) : null
                  }
                />
              </div>,
              document.body,
            )
          : null}

        {expanded ? (
          <>
            {children.map((row) => renderRow(row, true))}
            {hasSubtasks ? (
              <div className="ml-4 border-l border-[var(--border)]/75 pl-2 pt-0.5 pb-1">
                <button
                  type="button"
                  data-no-drag
                  onClick={(event) => {
                    event.stopPropagation();
                    toggleSubtasks(session.session_id, subtasksOpen);
                  }}
                  aria-expanded={subtasksOpen}
                  className="flex w-full items-center justify-between gap-1.5 rounded-md px-1.5 py-[3px] text-left text-[10.5px] font-semibold text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_4%,transparent)] hover:text-[var(--foreground)]"
                >
                  <span className="inline-flex items-center gap-1">
                    <ChevronRight
                      size={10}
                      className={`transition-transform ${subtasksOpen ? "rotate-90" : ""}`}
                    />
                    {t("Subtasks")}
                  </span>
                  <span className="text-[10px] font-medium tabular-nums opacity-85">
                    {(() => {
                      const rawLabel =
                        activeTaskCount > 0
                          ? t("{{total}} items · running {{active}}/{{limit}}", {
                              total: subtasks.length,
                              active: activeTaskCount,
                              limit: taskLimit,
                            })
                          : t("{{total}} items", { total: subtasks.length });
                      return subtasks.length === 1
                        ? rawLabel.replace(/\b1 items\b/, "1 item")
                        : rawLabel;
                    })()}
                  </span>
                </button>
                {subtasksOpen ? (
                  <div className="mt-0.5 flex flex-col gap-px pl-1">
                    {subtasks.map((task) => {
                      const running = RUNNING_TASK_STATUSES.has(task.status);
                      const failed = task.status === "failed";
                      const cancelled = task.status === "cancelled";
                      const taskActive = activeSessionId === task.session_id;
                      const mode = t(getModeBadgeLabel(task.capability));
                      const stageOrStatus =
                        running && task.stage
                          ? t(backgroundStageLabel(task.stage))
                          : t(backgroundStatusLabel(task.status));
                      const title = task.prompt?.trim() || mode;
                      return (
                        <div
                          key={task.session_id}
                          onClick={(event) => {
                            event.stopPropagation();
                            void onSelect(task.session_id);
                          }}
                          className={`group/subtask flex min-h-[29px] cursor-pointer items-center gap-1.5 rounded-[7px] px-1.5 py-[3px] transition-colors ${
                            taskActive
                              ? "bg-[color-mix(in_srgb,var(--primary)_10%,transparent)]"
                              : "hover:bg-[color-mix(in_srgb,var(--foreground)_4.5%,transparent)]"
                          }`}
                        >
                          <span
                            className={`h-[6px] w-[6px] shrink-0 rounded-full ${
                              failed
                                ? "bg-[var(--destructive)]"
                                : cancelled
                                  ? "bg-[var(--muted-foreground)] opacity-60"
                                  : running
                                    ? "animate-pulse bg-[var(--primary)]"
                                    : "bg-[var(--success)]"
                            }`}
                          />
                          <div className="flex min-w-0 flex-1 flex-col gap-px">
                            <span className="truncate text-[11.5px] leading-[1.3] text-[var(--foreground)]">
                              {title}
                            </span>
                            <span
                              className={`truncate text-[10px] leading-[1.25] ${
                                failed
                                  ? "text-[var(--destructive)]"
                                  : running
                                    ? "text-[var(--primary)]"
                                    : "text-[var(--muted-foreground)]"
                              }`}
                            >
                              {title === mode ? stageOrStatus : `${mode} · ${stageOrStatus}`}
                            </span>
                          </div>
                          <span className="flex shrink-0 items-center gap-0.5">
                            {(() => {
                              const taskTime = task.updated_at ?? task.created_at;
                              return typeof taskTime === "number" && taskTime > 0 ? (
                                <span className="text-[10px] tabular-nums text-[var(--muted-foreground)] group-hover/subtask:hidden group-focus-within/subtask:hidden [@media(hover:none)]:hidden">
                                  {formatRelativeTime(taskTime, i18n.language)}
                                </span>
                              ) : null;
                            })()}
                            <span className="hidden items-center gap-0.5 group-hover/subtask:inline-flex group-focus-within/subtask:inline-flex [@media(hover:none)]:inline-flex">
                              {running ? (
                                <button
                                  type="button"
                                  data-no-drag
                                  disabled={pendingTaskIds.has(task.session_id)}
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    runSidebarTaskAction(task.session_id, () =>
                                      onCancelBackgroundTask?.(
                                        session.session_id,
                                        task.session_id,
                                      ),
                                    );
                                  }}
                                  className="h-5 rounded-[5px] px-1.5 text-[10px] font-medium text-[var(--muted-foreground)] hover:bg-[color-mix(in_srgb,var(--destructive)_10%,transparent)] hover:text-[var(--destructive)] disabled:opacity-45"
                                >
                                  {t("Cancel task")}
                                </button>
                              ) : failed || cancelled ? (
                                <button
                                  type="button"
                                  data-no-drag
                                  disabled={
                                    activeTaskCount >= taskLimit ||
                                    pendingTaskIds.has(task.session_id)
                                  }
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    runSidebarTaskAction(task.session_id, () =>
                                      onRetryBackgroundTask?.(
                                        session.session_id,
                                        task.session_id,
                                      ),
                                    );
                                  }}
                                  className="h-5 rounded-[5px] px-1.5 text-[10px] font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-45"
                                >
                                  {t("Retry")}
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  data-no-drag
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    void onReferenceBackgroundTask?.(
                                      session.session_id,
                                      task.summary || task.prompt || "",
                                    );
                                  }}
                                  className="h-5 rounded-[5px] px-1.5 text-[10px] font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                                >
                                  {t("Reference")}
                                </button>
                              )}
                            </span>
                          </span>
                        </div>
                      );
                    })}
                    {onOpenBackgroundTasks ? (
                      <button
                        type="button"
                        data-no-drag
                        onClick={(event) => {
                          event.stopPropagation();
                          void onOpenBackgroundTasks(session.session_id);
                        }}
                        className="flex w-full items-center justify-between rounded-md px-1.5 py-[3px] text-left text-[10.5px] text-[var(--muted-foreground)] hover:bg-[color-mix(in_srgb,var(--foreground)_4%,transparent)] hover:text-[var(--foreground)]"
                      >
                        <span>{t("View all subtask details…")}</span>
                        <span aria-hidden>→</span>
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}
          </>
        ) : null}
      </div>
    );
  };

  /** A conversation row wrapped in the drag layer. */
  const renderSortableRow = (session: SessionSummary) => {
    if (!onReorder) return renderRow(session);
    const { style, ...handlers } = drag.getItemProps(session.session_id);
    const dragging = drag.draggingId === session.session_id;
    return (
      <div
        key={session.session_id}
        data-session-id={session.session_id}
        {...handlers}
        style={style}
        className={`rounded-lg ${
          dragging
            ? "bg-background/85 shadow-lg ring-1 ring-border/70"
            : ""
        }`}
      >
        {renderRow(session)}
      </div>
    );
  };

  /**
   * A collapsible group — a mastery topic or a reading collection —
   * standing at the same level as a single conversation, and dragged like one.
   *
   * Only the heading takes the press that starts a drag: grabbing a group by
   * one of its rows and watching the whole block move is not what that press
   * meant. The wrapper is still what the drag measures and shifts, so the gap a
   * dragged group leaves behind is its real height — which is also why its
   * spacing is padding rather than margin, since a margin sits outside the box
   * the drag measures.
   */
  const renderGroup = (entry: SidebarGroupEntry) => {
    const collapsed = collapsedGroups.has(entry.id);
    const recent = entry.group === "recent";
    const limit = recent ? groupLimits[entry.id] ?? 5 : entry.rows.length;
    // Keep the active conversation visible, including older deep links.
    const activeIndex = entry.rows.findIndex(row => row.session_id === activeSessionId);
    const visibleRows = entry.rows.slice(0, limit);
    if (activeIndex >= limit && visibleRows.length) {
      visibleRows[visibleRows.length - 1] = entry.rows[activeIndex];
    }
    const sortable = Boolean(onReorder);
    const { style, ...handlers } = drag.getItemProps(entry.id);
    const dragging = drag.draggingId === entry.id;
    return (
      <div
        key={entry.id}
        data-group-id={entry.id}
        ref={sortable ? handlers.ref : undefined}
        style={sortable ? style : undefined}
        className={`${recent ? "pt-5" : "pt-1.5"} first:pt-0 ${
          dragging
            ? "rounded-lg bg-background/85 shadow-lg ring-1 ring-border/70"
            : ""
        }`}
      >
        <button
          type="button"
          onPointerDown={sortable ? handlers.onPointerDown : undefined}
          onClickCapture={sortable ? handlers.onClickCapture : undefined}
          onKeyDown={sortable ? handlers.onKeyDown : undefined}
          onDragStartCapture={
            sortable ? handlers.onDragStartCapture : undefined
          }
          onClick={() => toggleGroup(entry.id)}
          aria-expanded={!collapsed}
          // A quiet title, not a section banner: the same size and the same ink
          // as the conversation titles it sits among, one weight heavier, with
          // its mark column holding the two in one left edge. Earlier passes
          // had it a hair smaller than a caption and uppercase, which shouted
          // in a list of 12.5px rows and did nothing whatsoever to the CJK
          // titles most of these groups actually carry.
          className="group/heading flex w-full min-w-0 items-center gap-1.5 rounded-lg px-1.5 py-1 text-left text-[12.5px] font-medium text-[var(--foreground)] transition-colors hover:bg-background/40 hover:text-[var(--foreground)]"
        >
          {!recent && <GroupMark />}
          <span className="min-w-0 truncate">{recent ? t("Recent") : entry.label}</span>
          {/* The caret follows the words rather than introducing them — a
              title that can be folded, instead of a row of controls with a
              label attached. */}
          <ChevronDown
            size={11}
            strokeWidth={2}
            className={`shrink-0 opacity-50 transition-[transform,opacity] duration-150 group-hover/heading:opacity-80 ${
              collapsed ? "-rotate-90" : ""
            }`}
          />
          <span className="flex-1" />
          {/* Only while folded. An open group has its conversations on screen;
              counting them for the reader is a number that says nothing. */}
          {collapsed ? (
            <span className="shrink-0 text-[10.5px] tabular-nums opacity-50">
              {entry.rows.length}
            </span>
          ) : null}
        </button>
        {collapsed ? null : (
          <div className={recent ? "" : "ml-1.5 border-l border-[var(--border)]/40 pl-1"}>
            {visibleRows.map((session) => renderRow(session))}
            {entry.rows.length > limit && (
              <button type="button" className="px-2 py-1 text-xs text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                onClick={() => setGroupLimits(previous => ({ ...previous, [entry.id]: limit + 5 }))}>
                {t("Show more")}
              </button>
            )}
          </div>
        )}
      </div>
    );
  };

  if (timeline) {
    const time = (row: SessionSummary) =>
      timeline.sort === "createdAt" ? row.created_at : row.updated_at;
    const found = roots.filter((row) =>
      matches(displaySessionTitle(row.title, placeholderLabel), timeline.query),
    );
    return (
      <div className="py-0.5">
        {workspaceMoveError && <p role="alert" className="px-2 py-1 text-xs text-[var(--destructive)]">{workspaceMoveError}</p>}
        <RecordGroups
          rows={found
            .filter((row) => !row.preferences?.pinned)
            .sort((a, b) => time(b) - time(a))}
          lead={{
            label: t("navigation.pinned"),
            rows: found.filter((row) => row.preferences?.pinned),
          }}
          view={timeline}
          time={time}
          renderRow={(row) => renderRow(row)}
          empty={
            <p className="dt-navigation-empty">
              {timeline.query ? t("navigation.noResults") : emptyLabel ?? t("navigation.noSessions")}
            </p>
          }
        />
      </div>
    );
  }

  return (
    <div className="py-0.5">
      {workspaceMoveError && <p role="alert" className="px-2 py-1 text-xs text-[var(--destructive)]">{workspaceMoveError}</p>}
      {entries.map((entry) =>
        entry.kind === "group"
          ? renderGroup(entry)
          : renderSortableRow(entry.session),
      )}

    </div>
  );
}

/**
 * What a group wears in the column where its conversations carry their status
 * mark.
 *
 * Mastery paths and reading collections used to show a lucide glyph here
 * (`Route` / `BookText`). At 12px those sat in the same column as a session's
 * status mark, at the same size, in an entirely different visual language —
 * which is what made a mixed list read as two lists spliced together. A
 * group's own title already says what kind of group it is, so the column is
 * simply left empty for them.
 *
 * The fixed-width box is what holds the alignment — group titles and
 * conversation titles start at the same x whether or not anything is drawn.
 */
function GroupMark() {
  return <span className="flex w-3 shrink-0 items-center justify-center" />;
}
