"use client";

import { useEffect, useState } from "react";

import {
  readCachedChatWorkspaces,
  readCachedChatWorkspacesError,
  writeCachedChatWorkspaces,
  writeCachedChatWorkspacesError,
} from "@/lib/chat-workspaces-cache";
import { subscribeSessionChanges } from "@/lib/session-events";
import {
  listWorkspaces,
  type ChatWorkspaceRegistration,
} from "@/lib/workspaces-api";

/**
 * The workspaces a conversation can be filed under.
 *
 * Only the user-created ones: ``system`` is a read-only configuration snapshot
 * and ``general`` is the absence of a binding, so neither is a destination. A
 * workspace is created and renamed from settings, and a conversation is moved
 * from three different surfaces (composer pill, sidebar row menu, chat header),
 * so every surface reloads on the same signal the session list uses instead of
 * each keeping its own idea of what exists.
 *
 * The last successful rows live in ``lib/chat-workspaces-cache`` so a sidebar
 * remount paints the known workspace immediately instead of the fallback. That
 * module knows nothing about React; auth transitions clear it on logout/login.
 */
export function useChatWorkspaces() {
  const [workspaces, setWorkspaces] = useState<ChatWorkspaceRegistration[]>(
    readCachedChatWorkspaces,
  );
  const [error, setError] = useState(readCachedChatWorkspacesError);

  useEffect(() => {
    let alive = true;
    const refresh = () =>
      void listWorkspaces(true)
        .then((rows) => {
          const next = rows.filter((row) => row.kind === "workspace");
          writeCachedChatWorkspaces(next);
          if (!alive) return;
          setWorkspaces(next);
          setError("");
        })
        .catch((err) => {
          const message = err instanceof Error ? err.message : String(err);
          writeCachedChatWorkspacesError(message);
          if (alive) setError(message);
        });
    refresh();
    const unsubscribe = subscribeSessionChanges(refresh);
    return () => {
      alive = false;
      unsubscribe();
    };
  }, []);

  return { workspaces, error };
}
