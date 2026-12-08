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

function emit(next: CompanionUnreadState) {
  sharedState = next;
  for (const listener of listeners) {
    listener(sharedState);
  }
}

async function fetchSnapshot(): Promise<void> {
  if (inFlightFetch) return inFlightFetch;
  inFlightFetch = (async () => {
    try {
      const next = await getCompanionUnread();
      emit({
        companion_id: next.companion_id ?? null,
        unread_count: Math.max(0, Number(next.unread_count || 0)),
        last_proactive_at: next.last_proactive_at ?? null,
        has_delivery_failure: Boolean(next.has_delivery_failure),
      });
    } catch {
      // Unauthenticated / offline / partners module disabled — keep quiet.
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

function openStream() {
  if (typeof window === "undefined" || typeof EventSource === "undefined") {
    return;
  }
  if (activeSource || listeners.size === 0) return;

  try {
    const source = new EventSource(companionUnreadStreamUrl(), {
      withCredentials: true,
    });
    activeSource = source;

    const handleUpdate = (event: MessageEvent) => {
      reconnectDelayMs = 2_000;
      try {
        const parsed = JSON.parse(String(event.data || "{}")) as Partial<CompanionUnreadState>;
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
      if (listeners.size === 0 || reconnectTimer !== null) return;
      const delay = reconnectDelayMs;
      reconnectDelayMs = Math.min(reconnectDelayMs * 2, 30_000);
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        openStream();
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
  if (!activeSource && listeners.size > 0) {
    openStream();
  }
}

function ensureStarted() {
  void fetchSnapshot();
  openStream();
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
  if (
    sharedState.companion_id === targetId &&
    sharedState.unread_count > 0
  ) {
    emit({ ...sharedState, unread_count: 0 });
  }
  try {
    await markCompanionRead(targetId, source);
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
  if (typeof window !== "undefined" && windowListenersAttached) {
    window.removeEventListener("focus", handleWindowActive);
    document.removeEventListener("visibilitychange", handleWindowActive);
    windowListenersAttached = false;
  }
}
