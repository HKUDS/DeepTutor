"use client";

import { activeWorkspaceId, navigateTask } from "@/lib/workspace-scope";
import { sessionWorkspaceId } from "@/lib/session-api";
import { browserStorage } from "@/shared/storage";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { LayoutSidebarShell } from "@/features/ui-layout/slots";
import { reconcileUnread } from "@/lib/session-unread";
import { reconcileLiveSessionIds } from "@/lib/chat-idle-recovery";
import { LogoutButton } from "@/components/auth/LogoutButton";
import { AdminLink } from "@/components/auth/AdminLink";
import { ProfileLink } from "@/components/auth/ProfileLink";
import { useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import {
  deleteSession,
  getBackgroundTasks,
  listAllSessions,
  updateSessionOrganization,
  updateSessionTitle,
  type ParallelTaskOverview,
  type SessionOrganizationPatch,
  type SessionSummary,
} from "@/lib/session-api";
import {
  fetchReadingCollectionIndex,
  type ReadingCollectionLabel,
} from "@/lib/reading-workspace-api";
import {
  fetchMasteryTopicIndex,
  type MasteryTopicLabel,
} from "@/lib/learning-api";
import { bookPageOf, notePageIdOf, readingWorkspaceIdOf, sessionRoute } from "@/lib/mastery-session";
import { bookRoute, readingCollectionRoute } from "@/lib/learning-routes";
import { subscribeSessionChanges } from "@/lib/session-events";

function isViewingSession(session: SessionSummary | undefined): boolean {
  if (!session) return false;
  // The persistent runtime retains its selection on Resources. Read the URL
  // after the mutation resolves, since navigation can also happen in flight.
  const current = new URL(window.location.href);
  if (activeWorkspaceId() !== sessionWorkspaceId(session)) return false;
  const target = new URL(sessionRoute(session), current.origin);
  const normalizePath = (pathname: string) => pathname.replace(/\/$/, "")
    .split("/").map(segment => encodeURIComponent(decodeURIComponent(segment))).join("/");
  try {
    const pathname = normalizePath(current.pathname);
    // Learning conversations can also be opened through the generic chat route.
    if (pathname === `/chat/${encodeURIComponent(session.session_id)}`) return true;
    return pathname === normalizePath(target.pathname) &&
      (!target.searchParams.has("chat") ||
        current.searchParams.get("chat") === target.searchParams.get("chat"));
  } catch {
    return false;
  }
}

export default function WorkspaceSidebar() {
  const { t } = useTranslation();
  const router = useRouter();
  const {
    newSession,
    configureSession,
    forgetSession,
    selectedSessionId,
    sessionStatuses,
    sidebarRefreshToken,
    backgroundTasksBySession,
    cancelBackgroundTask,
    retryBackgroundTask,
    referenceBackgroundResult,
  } = useChatStateAdapter();
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [hydratedTasksBySession, setHydratedTasksBySession] = useState<
    Record<string, ParallelTaskOverview>
  >({});
  const [masteryTopics, setMasteryTopics] = useState<MasteryTopicLabel[]>([]);
  const [readingCollections, setReadingCollections] = useState<
    ReadingCollectionLabel[]
  >([]);
  const [loadingSessions, setLoadingSessions] = useState(false);
  const [sessionsFailed, setSessionsFailed] = useState(false);
  const hasLoadedSessionsRef = useRef(false);
  const refreshRequestRef = useRef(0);

  const refreshSessions = useCallback(async () => {
    const request = ++refreshRequestRef.current;
    if (!hasLoadedSessionsRef.current) {
      setLoadingSessions(true);
    }
    try {
      // Only this workspace's conversations: switching workspace is switching
      // stores. Topic labels only name a group heading, so a failure to load
      // them must not cost the session list.
      const [nextSessions, nextTopics, nextCollections] =
        await Promise.all([
          listAllSessions({ force: true }),
          fetchMasteryTopicIndex().catch(() => [] as MasteryTopicLabel[]),
          fetchReadingCollectionIndex().catch(() => [] as ReadingCollectionLabel[]),
        ]);
      if (request !== refreshRequestRef.current) return;
      setSessions(nextSessions);
      setMasteryTopics(nextTopics);
      setReadingCollections(nextCollections);
      hasLoadedSessionsRef.current = true;
      setSessionsFailed(false);
      const candidateParents = nextSessions.filter(
        (s) => !s.preferences?.archived && !s.preferences?.parent_session_id,
      );
      if (candidateParents.length > 0 && typeof getBackgroundTasks === "function") {
        void (async () => {
          const batchSize = 10;
          const nextMap: Record<string, ParallelTaskOverview> = {};
          for (let i = 0; i < candidateParents.length; i += batchSize) {
            if (request !== refreshRequestRef.current) return;
            const batch = candidateParents.slice(i, i + batchSize);
            const entries = await Promise.all(
              batch.map(async (parent) => {
                try {
                  const overview = await getBackgroundTasks(parent.session_id);
                  return overview ? ([parent.session_id, overview] as const) : null;
                } catch {
                  return null;
                }
              }),
            );
            for (const entry of entries) {
              if (entry && entry[1].tasks.length > 0) {
                nextMap[entry[0]] = entry[1];
              }
            }
          }
          if (request !== refreshRequestRef.current) return;
          if (Object.keys(nextMap).length > 0) {
            setHydratedTasksBySession((prev) => ({ ...prev, ...nextMap }));
          }
        })();
      }
    } catch (error) {
      console.error("Failed to load sessions", error);
      if (request === refreshRequestRef.current)
        setSessionsFailed(!hasLoadedSessionsRef.current);
    } finally {
      if (request === refreshRequestRef.current) setLoadingSessions(false);
    }
  }, []);

  // First mount shows the skeleton; subsequent refreshes triggered by
  // ``sidebarRefreshToken`` (STREAM_END, server-side session bind,
  // turn deletion) silently swap in the new list. Resetting the ref
  // each refresh briefly re-renders the loading skeleton, which the
  // user perceives as a flicker on every message send / Answer Now.
  useEffect(() => {
    void refreshSessions();
  }, [refreshSessions, sidebarRefreshToken]);

  // The token above covers mutations made through the chat runtime. A restore
  // from Settings › Archive, or a delete from another surface, arrives on the
  // bus instead.
  useEffect(
    () => subscribeSessionChanges(() => void refreshSessions()),
    [refreshSessions],
  );

  useEffect(() => {
    const onTasksChanged = (event: Event) => {
      const detail = (
        event as CustomEvent<{
          parentSessionId?: string;
          overview?: ParallelTaskOverview;
        }>
      ).detail;
      if (!detail?.parentSessionId || !detail.overview) return;
      setHydratedTasksBySession((prev) => ({
        ...prev,
        [detail.parentSessionId!]: detail.overview!,
      }));
    };
    window.addEventListener("deeptutor:background-tasks-changed", onTasksChanged);
    return () =>
      window.removeEventListener("deeptutor:background-tasks-changed", onTasksChanged);
  }, []);

  // What the runtime knows about turns in flight, folded onto the server's
  // list so a row's avatar spins for the turn it is actually running.
  //
  // ``sessionStatuses`` holds running sessions only, which is why it doubles as
  // the "streaming right now" set the sidebar orders by. That set is the
  // client's own view on purpose: a persisted ``status`` of "running" outlives
  // the turn that wrote it whenever a turn dies without a terminal event, and
  // ordering by it would nail a long-dead conversation to the top.
  const liveSessionIds = useMemo(
    () => reconcileLiveSessionIds(sessionStatuses, sessions),
    [sessionStatuses, sessions],
  );
  const liveSessions = useMemo(
    () =>
      sessions.map((session) => {
        if (!liveSessionIds.has(session.session_id)) return session;
        const runtime = sessionStatuses[session.session_id];
        return runtime
          ? {
              ...session,
              status: runtime.status,
              active_turn_id: runtime.activeTurnId || session.active_turn_id,
            }
          : session;
      }),
    [liveSessionIds, sessionStatuses, sessions],
  );

  // Track which sessions finished while the reader was elsewhere. This lives
  // here rather than in a list component because the lists unmount as the
  // reader moves between surfaces, and because this is where the runtime
  // status map — the only honest source for "still running" — is held.
  useEffect(() => {
    reconcileUnread(liveSessionIds, selectedSessionId);
  }, [liveSessionIds, selectedSessionId]);

  // Starting a new chat must NOT touch whatever else is running.
  //
  // This used to call `cancelStreamingTurn()` first, on the reasoning that a
  // fresh chat should not "inherit" a still-running turn. It cannot: that
  // function cancels the *currently selected* session's turn — sending
  // `cancel_turn` to the backend and dropping its socket — so opening a new
  // chat killed the answer you had just asked for in the previous one. Ask a
  // question, start another chat, and the first conversation was left with
  // your message and no reply, permanently.
  //
  // Nothing was needed in its place. `selectFreshDraft` keys the new draft
  // separately and leaves the old entry in the map — it even refuses to evict
  // sessions whose status is `running`, which is the architecture stating
  // outright that background conversations are meant to keep going.
  const handleNewChat = useCallback(() => {
    newSession({ workspaceId: activeWorkspaceId() || null });
    navigateTask("/chat", router.push);
  }, [newSession, router]);

  // A study conversation opens on its own path, not in the main chat: the
  // outline, the waypoint header and the tutor's own composer are the context
  // it was held in, and /chat would drop all three.
  const handleSelectSession = useCallback(
    async (sessionId: string) => {
      const session = sessions.find((item) => item.session_id === sessionId);
      navigateTask(session ? sessionRoute(session) : `/chat/${sessionId}`, router.push);
    },
    [router, sessions],
  );

  const handleRenameSession = useCallback(
    async (sessionId: string, title: string) => {
      const updated = await updateSessionTitle(sessionId, title, sessionWorkspaceId(sessions.find(item => item.session_id === sessionId)));
      setSessions((prev) =>
        prev.map((session) =>
          session.session_id === sessionId
            ? {
                ...session,
                title: updated.title,
                updated_at: updated.updated_at,
              }
            : session,
        ),
      );
    },
    [sessions],
  );

  const handleDeleteSession = useCallback(
    async (sessionId: string) => {
      if (!window.confirm(t("Permanently delete this chat and its tutor threads? This cannot be undone."))) return;
      const deleted = sessions.find(item => item.session_id === sessionId);
      await deleteSession(sessionId, sessionWorkspaceId(deleted));
      setSessions((prev) =>
        prev.filter((session) => session.session_id !== sessionId),
      );
      forgetSession?.(sessionId);
      if (isViewingSession(deleted)) {
        // A conversation open beside a reading material, book chapter, or note
        // should leave the learner on that document, not throw them to /chat.
        const workspaceId = sessionWorkspaceId(deleted);
        const readingId = deleted ? readingWorkspaceIdOf(deleted) : "";
        const book = deleted ? bookPageOf(deleted) : null;
        const notePageId = deleted ? notePageIdOf(deleted) : "";
        const destination = readingId
          ? readingCollectionRoute(readingId, workspaceId)
          : book
            ? bookRoute(book.bookId, book.pageId || null, workspaceId)
            : notePageId
              ? `/co-writer/${encodeURIComponent(notePageId)}`
              : "/chat";
        navigateTask(destination, router.push);
      }
    },
    [forgetSession, router, t, sessions],
  );

  const handleOrganizeSession = useCallback(
    async (sessionId: string, patch: SessionOrganizationPatch) => {
      const source = sessions.find(item => item.session_id === sessionId);
      const updated = await updateSessionOrganization(sessionId, patch, sessionWorkspaceId(source));
      const movedAway = "workspace_id" in patch &&
        (updated.preferences?.workspace_id || "") !== sessionWorkspaceId(source);
      if ("workspace_id" in patch) {
        if (movedAway) forgetSession?.(sessionId);
        else configureSession({ workspaceId: updated.preferences?.workspace_id ?? null }, sessionId);
        if (source && isViewingSession(source)) {
          navigateTask(sessionRoute({ ...source,
            preferences: updated.preferences, content_workspace_id: updated.preferences?.workspace_id || "" }), router.push);
        }
      }
      // A conversation moved to another workspace has left this list.
      setSessions((previous) =>
        movedAway
          ? previous.filter((session) => session.session_id !== sessionId)
          : previous.map((session) =>
              session.session_id === sessionId
                ? { ...session, updated_at: updated.updated_at, preferences: updated.preferences }
                : session,
            ),
      );
    },
    [configureSession, forgetSession, sessions, router],
  );

  const mergedBackgroundTasks = useMemo(() => {
    const merged: Record<string, ParallelTaskOverview> = {
      ...hydratedTasksBySession,
    };
    for (const [parentId, overview] of Object.entries(backgroundTasksBySession ?? {})) {
      if (overview) merged[parentId] = overview;
    }
    return merged;
  }, [backgroundTasksBySession, hydratedTasksBySession]);

  const handleExpandParentSubtasks = useCallback(async (parentSessionId: string) => {
    try {
      const overview = await getBackgroundTasks(parentSessionId);
      setHydratedTasksBySession((prev) => ({ ...prev, [parentSessionId]: overview }));
    } catch {
      /* best-effort sidebar refresh */
    }
  }, []);

  const handleCancelBackgroundTask = useCallback(
    async (parentSessionId: string, childSessionId: string) => {
      await cancelBackgroundTask(childSessionId, parentSessionId);
      const overview = await getBackgroundTasks(parentSessionId).catch(() => null);
      if (overview) {
        setHydratedTasksBySession((prev) => ({ ...prev, [parentSessionId]: overview }));
      }
    },
    [cancelBackgroundTask],
  );

  const handleRetryBackgroundTask = useCallback(
    async (parentSessionId: string, childSessionId: string) => {
      await retryBackgroundTask(childSessionId, parentSessionId);
      const overview = await getBackgroundTasks(parentSessionId).catch(() => null);
      if (overview) {
        setHydratedTasksBySession((prev) => ({ ...prev, [parentSessionId]: overview }));
      }
    },
    [retryBackgroundTask],
  );

  const handleOpenBackgroundTasks = useCallback(
    async (parentSessionId: string) => {
      browserStorage.writeRaw(
        "local",
        `deeptutor.parallelDrawer.collapsed.${parentSessionId}`,
        "0",
      );
      await handleSelectSession(parentSessionId);
      window.dispatchEvent(
        new CustomEvent("deeptutor:expand-parallel-drawer", {
          detail: { parentSessionId },
        }),
      );
    },
    [handleSelectSession],
  );

  const handleReferenceBackgroundTask = useCallback(
    async (parentSessionId: string, summary: string) => {
      if (selectedSessionIdRef.current !== parentSessionId) {
        await handleSelectSession(parentSessionId);
      }
      referenceBackgroundResult(summary);
    },
    [handleSelectSession, referenceBackgroundResult],
  );

  return (
    <LayoutSidebarShell
      showSessions
      sessions={liveSessions}
      liveSessionIds={liveSessionIds}
      masteryTopics={masteryTopics}
      readingCollections={readingCollections}
      activeSessionId={selectedSessionId}
      loadingSessions={loadingSessions}
      sessionsFailed={sessionsFailed}
      onRetrySessions={refreshSessions}
      onNewChat={handleNewChat}
      onSelectSession={handleSelectSession}
      onRenameSession={handleRenameSession}
      onDeleteSession={handleDeleteSession}
      onOrganizeSession={handleOrganizeSession}
      backgroundTasksBySession={mergedBackgroundTasks}
      onCancelBackgroundTask={handleCancelBackgroundTask}
      onRetryBackgroundTask={handleRetryBackgroundTask}
      onReferenceBackgroundTask={handleReferenceBackgroundTask}
      onOpenBackgroundTasks={handleOpenBackgroundTasks}
      onExpandParentSubtasks={handleExpandParentSubtasks}
      footerSlot={(collapsed) => (
        <>
          <ProfileLink collapsed={collapsed} />
          <AdminLink collapsed={collapsed} />
          <LogoutButton collapsed={collapsed} />
        </>
      )}
    />
  );
}
