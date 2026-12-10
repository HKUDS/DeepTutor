"use client";

import { useCallback, useSyncExternalStore } from "react";
import {
  companionUnreadStreamUrl,
  getCompanionUnread,
  markCompanionRead,
  type CompanionUnreadState,
} from "@/lib/partners-api";

export function formatUnreadBadge(count: number): string | null {
  if (!Number.isFinite(count) || count <= 0) return null;
  return count > 99 ? "99+" : String(Math.floor(count));
}

const EMPTY_STATE: CompanionUnreadState = {
  companion_id: null,
  unread_count: 0,
  last_proactive_at: null,
  has_delivery_failure: false,
};

type Listener = (state: CompanionUnreadState) => void;

let sharedState: CompanionUnreadState = { ...EMPTY_STATE };
const listeners = new Set<Listener>();
let activeSource: EventSource | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let reconnectDelayMs = 2_000;
let windowListenersAttached = false;
let inFlightFetch: Promise<void> | null = null;
// Monotonic version bumped on every local optimistic mutation or SSE frame
// so an older in-flight snapshot response cannot clobber fresher state.
let stateVersion = 0;

function statesEqual(a: CompanionUnreadState, b: CompanionUnreadState): boolean {
  return (
    a.companion_id === b.companion_id &&
    a.unread_count === b.unread_count &&
    a.last_proactive_at === b.last_proactive_at &&
    a.has_delivery_failure === b.has_delivery_failure
  );
}

function emit(next: CompanionUnreadState) {
  if (statesEqual(sharedState, next)) return;
  sharedState = next;
  for (const listener of listeners) {
    listener(sharedState);
  }
}

async function fetchSnapshot(): Promise<void> {
  if (inFlightFetch) return inFlightFetch;
  const startedVersion = stateVersion;
  inFlightFetch = (async () => {
    try {
      const next = await getCompanionUnread();
      // Discard stale snapshot if an optimistic markRead or SSE update happened
      // while the HTTP request was in flight.
      if (stateVersion !== startedVersion) {
        if (!sharedState.companion_id && next.companion_id) {
          emit({ ...sharedState, companion_id: next.companion_id });
        }
        return;
      }
      const companionId = next.companion_id ?? null;
      emit({
        companion_id: companionId,
        unread_count: Math.max(0, Number(next.unread_count || 0)),
        last_proactive_at: next.last_proactive_at ?? null,
        has_delivery_failure: Boolean(next.has_delivery_failure),
      });
      // Only open an SSE stream when the user actually has a companion.
      if (companionId && listeners.size > 0 && !activeSource) {
        openStream(companionId);
      } else if (!companionId) {
        closeStream();
      }
    } catch {
      // Unauthenticated / offline / partners module disabled — do not open SSE.
      closeStream();
    } finally {
      inFlightFetch = null;
    }
  })();
  return inFlightFetch;
}

function closeStream() {
  if (reconnectTimer !== null) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (activeSource) {
    activeSource.close();
    activeSource = null;
  }
}

function openStream(companionId?: string | null) {
  if (typeof window === "undefined" || typeof EventSource === "undefined") {
    return;
  }
  const targetId = companionId ?? sharedState.companion_id;
  if (!targetId || activeSource || listeners.size === 0) return;

  try {
    const source = new EventSource(companionUnreadStreamUrl(targetId), {
      withCredentials: true,
    });
    activeSource = source;

    const handleUpdate = (event: MessageEvent) => {
      reconnectDelayMs = 2_000;
      try {
        const parsed = JSON.parse(String(event.data || "{}")) as Partial<CompanionUnreadState>;
        // Ignore frames targeting a different companion than this user's active one.
        if (
          sharedState.companion_id &&
          parsed.companion_id &&
          parsed.companion_id !== sharedState.companion_id
        ) {
          return;
        }
        stateVersion += 1;
        emit({
          companion_id:
            parsed.companion_id !== undefined
              ? parsed.companion_id
              : sharedState.companion_id,
          unread_count: Math.max(0, Number(parsed.unread_count ?? 0)),
          last_proactive_at:
            parsed.last_proactive_at !== undefined
              ? parsed.last_proactive_at
              : sharedState.last_proactive_at,
          has_delivery_failure: Boolean(parsed.has_delivery_failure),
        });
      } catch {
        // Ignore malformed SSE frame.
      }
    };

    source.addEventListener("unread_updated", handleUpdate as EventListener);
    source.onerror = () => {
      source.close();
      if (activeSource === source) activeSource = null;
      if (listeners.size === 0 || reconnectTimer !== null || !sharedState.companion_id) {
        return;
      }
      const delay = reconnectDelayMs;
      reconnectDelayMs = Math.min(reconnectDelayMs * 2, 30_000);
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        void fetchSnapshot();
      }, delay);
    };
  } catch {
    // EventSource unavailable in non-browser environment.
  }
}

function handleWindowActive() {
  if (typeof document !== "undefined" && document.visibilityState === "hidden") {
    return;
  }
  void fetchSnapshot();
}

function ensureStarted() {
  void fetchSnapshot();
  if (typeof window !== "undefined" && !windowListenersAttached) {
    window.addEventListener("focus", handleWindowActive);
    document.addEventListener("visibilitychange", handleWindowActive);
    windowListenersAttached = true;
  }
}

function maybeStop() {
  if (listeners.size > 0) return;
  closeStream();
  if (typeof window !== "undefined" && windowListenersAttached) {
    window.removeEventListener("focus", handleWindowActive);
    document.removeEventListener("visibilitychange", handleWindowActive);
    windowListenersAttached = false;
  }
}

/** Optimistically clear unread count and persist read state on the server. */
export async function markCompanionUnreadCleared(
  partnerId?: string | null,
  source = "web",
): Promise<void> {
  const targetId = partnerId || sharedState.companion_id;
  if (!targetId) return;
  stateVersion += 1;
  if (
    sharedState.companion_id === targetId &&
    sharedState.unread_count > 0
  ) {
    emit({ ...sharedState, unread_count: 0 });
  }
  try {
    await markCompanionRead(targetId, source);
    stateVersion += 1;
    if (sharedState.companion_id === targetId) {
      emit({ ...sharedState, unread_count: 0 });
    }
  } catch {
    // Reconcile on next focus / SSE frame.
  }
}

function subscribeToStore(onStoreChange: () => void): () => void {
  const listener: Listener = () => onStoreChange();
  listeners.add(listener);
  ensureStarted();
  return () => {
    listeners.delete(listener);
    maybeStop();
  };
}

function subscribeNoop(): () => void {
  return () => {};
}

function getSnapshot(): CompanionUnreadState {
  return sharedState;
}

function getServerSnapshot(): CompanionUnreadState {
  return EMPTY_STATE;
}

export function useCompanionUnread(enabled = true) {
  const state = useSyncExternalStore(
    enabled ? subscribeToStore : subscribeNoop,
    enabled ? getSnapshot : getServerSnapshot,
    getServerSnapshot,
  );

  const markRead = useCallback(
    async (partnerId?: string | null, source = "web") => {
      await markCompanionUnreadCleared(partnerId, source);
    },
    [],
  );

  const refresh = useCallback(async () => {
    await fetchSnapshot();
  }, []);

  return {
    companionId: state.companion_id,
    unreadCount: state.unread_count,
    badgeLabel: formatUnreadBadge(state.unread_count),
    lastProactiveAt: state.last_proactive_at,
    hasDeliveryFailure: state.has_delivery_failure,
    markRead,
    refresh,
  };
}

/** Test-only reset for isolated Vitest runs. */
export function __resetCompanionUnreadStoreForTest() {
  closeStream();
  listeners.clear();
  sharedState = { ...EMPTY_STATE };
  reconnectDelayMs = 2_000;
  inFlightFetch = null;
  stateVersion = 0;
  if (typeof window !== "undefined" && windowListenersAttached) {
    window.removeEventListener("focus", handleWindowActive);
    document.removeEventListener("visibilitychange", handleWindowActive);
    windowListenersAttached = false;
  }
}
