"use client";

import { masterySessionRoute as existingMasterySessionRoute } from "@/lib/learning-routes";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  useChatStateAdapter,
  type SessionConfiguration,
} from "@/features/chat/ChatStateAdapter";
import { MASTERY_CAPABILITY_VALUE } from "@/features/capabilities/presentation";
import { useMasteryPathActivity } from "@/hooks/useMasteryPathActivity";
import {
  fetchMasteryTopic,
  fetchMasteryTopicSessions,
  MasteryRequestError,
  type MasteryTopic,
} from "@/lib/learning-api";
import {
  isMasteryDraftSessionReady,
  isMasteryDraftSendReady,
  type MasteryDraftRouteGuard,
} from "@/lib/mastery-study-route";
import type { MasteryMode } from "@/lib/mastery-mode";
import { consumePendingLLMSelection } from "@/lib/pending-llm-selection";
import { getSessionOrganization } from "@/lib/session-api";
import { scopedUrl } from "@/lib/workspace-scope";
import { invalidateClientCache } from "@/lib/client-cache";
import { notifySessionsChanged } from "@/lib/session-events";
import { MASTERY_WORKSPACE_MODE } from "@/lib/workspace-mode";

/**
 * Resolves which topic and which chat session a study route is showing.
 *
 * Route → session is a small state machine: a bare `/sessions` route opens a
 * draft and rewrites the URL once the session exists, while a route that
 * names a session must first prove that session belongs to this topic. Both
 * paths key their bookkeeping on the route so a fast topic switch can never
 * apply a stale answer to the wrong screen.
 */
export function useMasteryStudySession(
  pathId: string,
  routeSessionId?: string,
  /**
   * What a conversation opened on this route is for. Only meaningful for a
   * new one: an existing conversation's kind was decided when it was opened
   * and is read back from the server, because letting a URL restate it would
   * let a link hand a session tools its kind withholds.
   */
  requestedMode: MasteryMode = "study",
  reviewFolder?: string,
) {
  const router = useRouter();
  const { t } = useTranslation();
  const {
    state,
    newSession,
    configureSession,
    loadSession,
    showCachedSession,
  } = useChatStateAdapter();

  const [loadedTopic, setTopic] = useState<MasteryTopic | null>(null);
  const topic = loadedTopic?.path_id === pathId ? loadedTopic : null;
  const [topicError, setTopicError] = useState<string | null>(null);
  const currentRouteKey = `${pathId}:${routeSessionId || "new"}`;
  const [sessionResolution, setSessionResolution] = useState<{
    routeKey: string;
    error: string | null;
    isModuleCheck?: boolean;
  } | null>(null);
  const [draftBinding, setDraftBinding] = useState<{
    routeKey: string;
    draftKey: string;
    previousSessionId: string | null;
  } | null>(null);
  const initializedRouteRef = useRef("");
  // Retain the one-time handoff across StrictMode setup replay, but not route changes.
  const openingSelectionRef = useRef<{
    routeKey: string;
    selection: ReturnType<typeof consumePendingLLMSelection>;
  } | null>(null);
  useEffect(() => {
    if (
      openingSelectionRef.current !== null &&
      openingSelectionRef.current.routeKey !== currentRouteKey
    ) {
      openingSelectionRef.current = null;
    }
  }, [currentRouteKey]);
  const sessionLoadRef = useRef<AbortController | null>(null);
  const draftRouteGuardRef = useRef<MasteryDraftRouteGuard | null>(null);
  const activity = useMasteryPathActivity(pathId || null);

  useEffect(() => {
    let request: AbortController | undefined;
    const refreshTopic = async () => {
      request?.abort();
      const controller = new AbortController();
      request = controller;
      const { signal } = controller;
      try {
        const result = await fetchMasteryTopic(pathId, { cache: "no-store", signal });
        if (signal.aborted) return;
        setTopic((current) => current?.path_id === result.path_id && current.path_revision > result.path_revision ? current : result);
        setTopicError(null);
      } catch (reason: unknown) {
        if (signal.aborted) return;
        if (reason instanceof MasteryRequestError && reason.status === 404) {
          setTopic(null);
          if (routeSessionId) {
            try {
              const session = await getSessionOrganization(
                encodeURIComponent(routeSessionId), undefined, signal,
              );
              if (signal.aborted) return;
              if (!session.deleted_at && session.preferences?.former_mastery_path_id === pathId &&
                  !session.preferences.mastery_path_id &&
                  !session.preferences.workspace_mode) {
                invalidateClientCache("sessions:");
                invalidateClientCache("navigation:learning-index");
                notifySessionsChanged();
                router.replace(scopedUrl(`/chat/${encodeURIComponent(routeSessionId)}`));
                return;
              }
            } catch (sessionError) {
              if (signal.aborted) return;
              reason = sessionError;
            }
          }
        }
        setTopicError(
          reason instanceof Error ? reason.message : t("The learning map could not be loaded"),
        );
      }
    };
    void refreshTopic();
    window.addEventListener("focus", refreshTopic);
    return () => {
      request?.abort();
      window.removeEventListener("focus", refreshTopic);
    };
  }, [activity.revision, activity.signal, pathId, routeSessionId, router, t]);

  // A turn that just ended is the moment the map is most likely to have moved:
  // grading an answer and recording an assessment both happen inside one. The
  // socket normally says so first — but it is the only thing that does, and it
  // is the part most likely to be missing, since a reverse proxy that will not
  // upgrade WebSockets fails silently. Without this the rail then sits frozen
  // until the learner happens to switch windows and come back, which is the
  // one thing someone working through a question never does.
  const wasStreamingRef = useRef(false);
  const refreshActivity = activity.refresh;
  useEffect(() => {
    const streaming = state.isStreaming;
    if (wasStreamingRef.current && !streaming) refreshActivity();
    wasStreamingRef.current = streaming;
  }, [refreshActivity, state.isStreaming]);

  const knowledgeBases = useMemo(
    () =>
      topic?.sources
        .filter(
          (source) =>
            source.kind === "knowledge_base" &&
            source.available &&
            source.source_id,
        )
        .map((source) => source.source_id) ?? [],
    [topic],
  );
  const sessionConfiguration = useMemo<SessionConfiguration>(
    () => ({
      workspaceMode: MASTERY_WORKSPACE_MODE,
      // Sent only when opening a new conversation; a route that names an
      // existing one leaves the stored kind alone (see the parameter's note).
      ...(routeSessionId ? {} : { masterySessionMode: requestedMode }),
      // The study screen runs one action: the tutor loop. Stated here, at the
      // session's source of truth, rather than only asserted by the composer —
      // otherwise every configuration pass would reset it to chat and the
      // composer would set it back, once per render.
      capability: MASTERY_CAPABILITY_VALUE,
      masteryPathId: pathId,
      // Seed the topic's materials only for a conversation that does not exist
      // yet. On an existing session the server already holds the learner's
      // selection, including knowledge bases they added in the composer; the
      // configuration pass after loadSession would otherwise overwrite it
      // with the topic defaults on every mount (first reply, reload, revisit).
      ...(routeSessionId ? {} : { knowledgeBases }),
    }),
    [knowledgeBases, pathId, requestedMode, routeSessionId],
  );

  // Only leaving the route cancels its load. A refreshed learning map must
  // not reload the conversation while a turn is streaming (#1392).
  useEffect(
    () => () => {
      sessionLoadRef.current?.abort();
      initializedRouteRef.current = "";
    },
    [currentRouteKey],
  );

  useEffect(() => {
    if (topic?.path_id !== pathId) return;
    const routeKey = currentRouteKey;
    if (initializedRouteRef.current === routeKey) return;
    initializedRouteRef.current = routeKey;

    if (!routeSessionId) {
      draftRouteGuardRef.current = {
        routeKey,
        previousSessionId: state.sessionId,
      };
      let configuration = sessionConfiguration;
      if (requestedMode === "outline") {
        if (
          openingSelectionRef.current === null ||
          openingSelectionRef.current.routeKey !== routeKey
        ) {
          openingSelectionRef.current = {
            routeKey,
            selection: consumePendingLLMSelection(`mastery.outline.${pathId}`),
          };
        }
        configuration = {
          ...sessionConfiguration,
          llmSelection: openingSelectionRef.current.selection,
        };
      }
      const draftKey = newSession(configuration);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- record the draft created for this route.
      setDraftBinding({
        routeKey,
        draftKey,
        previousSessionId: state.sessionId,
      });
      return;
    }

    draftRouteGuardRef.current = null;
    const controller = new AbortController();
    sessionLoadRef.current = controller;

    void fetchMasteryTopicSessions(pathId, { cache: "no-store" })
      .then(async (topicSessions) => {
        if (controller.signal.aborted) return;
        const topicSession = topicSessions.find(
          (candidate) => candidate.session_id === routeSessionId,
        );
        if (!topicSession) {
          throw new Error(
            t(
              "This session belongs to a different topic. Open a session from this topic instead.",
            ),
          );
        }
        const cached = showCachedSession(routeSessionId);
        if (cached) {
          configureSession(
            sessionConfiguration,
            routeSessionId,
          );
        }
        await loadSession(routeSessionId, {
          signal: controller.signal,
          revalidate: Boolean(cached),
        });
        if (controller.signal.aborted) return;
        configureSession(
          sessionConfiguration,
          routeSessionId,
        );
        setSessionResolution({
          routeKey,
          error: null,
          isModuleCheck: topicSession.is_module_check,
        });
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setSessionResolution({
          routeKey,
          error:
            reason instanceof Error
              ? reason.message
              : t("This learning session could not be opened"),
        });
      });
  }, [
    configureSession,
    currentRouteKey,
    loadSession,
    newSession,
    pathId,
    requestedMode,
    routeSessionId,
    sessionConfiguration,
    showCachedSession,
    state.sessionId,
    t,
    topic,
  ]);

  useEffect(() => {
    const newSessionId = state.sessionId;
    if (
      routeSessionId ||
      !newSessionId ||
      !isMasteryDraftSessionReady({
        guard: draftRouteGuardRef.current,
        routeKey: currentRouteKey,
        sessionId: newSessionId,
        masteryPathId: state.masteryPathId,
        pathId,
      })
    )
      return;
    const destination = new URL(existingMasterySessionRoute(pathId, newSessionId), window.location.origin);
    if (reviewFolder) destination.searchParams.set("review_folder", reviewFolder);
    router.replace(
      `${destination.pathname}${destination.search}`,
      { scroll: false },
    );
  }, [
    currentRouteKey,
    pathId,
    routeSessionId,
    reviewFolder,
    router,
    state.masteryPathId,
    state.sessionId,
  ]);

  const sessionError =
    sessionResolution?.routeKey === currentRouteKey
      ? sessionResolution.error
      : null;
  const bindingMatches =
    topic?.path_id === pathId &&
    state.workspaceMode === MASTERY_WORKSPACE_MODE &&
    state.masteryPathId === pathId;
  const sessionLoading = routeSessionId
    ? sessionResolution?.routeKey !== currentRouteKey ||
      (!sessionError && (!bindingMatches || state.sessionId !== routeSessionId))
    : !bindingMatches ||
      !(
        isMasteryDraftSendReady({
          binding: draftBinding,
          routeKey: currentRouteKey,
          sessionKey: state.sessionKey,
          workspaceMode: state.workspaceMode,
          masteryPathId: state.masteryPathId,
          pathId,
          masterySessionMode: state.masterySessionMode,
        }) ||
        isMasteryDraftSessionReady({
          guard: draftBinding,
          routeKey: currentRouteKey,
          sessionId: state.sessionId,
          masteryPathId: state.masteryPathId,
          pathId,
        })
      );

  // The kind actually in force: what the server remembers for an existing
  // conversation, and what this route asked for while a new one is still
  // being created.
  const sessionMode: MasteryMode =
    (state.masterySessionMode as MasteryMode | null) || requestedMode;
  const acceptTopic = useCallback((result: MasteryTopic) => {
    setTopic((current) => current?.path_id === result.path_id && current.path_revision <= result.path_revision ? result : current);
  }, []);

  return {
    refreshActivity,
    topic,
    topicError,
    knowledgeBases,
    sessionError,
    sessionLoading,
    sessionMode,
    isModuleCheckSession:
      sessionResolution?.routeKey === currentRouteKey &&
      Boolean(sessionResolution.isModuleCheck),
    masteryEvents: activity.events,
    refreshTopic: activity.refresh,
    acceptTopic,
  };
}
