"use client";

import { useEffect, useState } from "react";

import { subscribeSessionChanges } from "@/lib/session-events";
import {
  listWorkspaces,
  type ChatWorkspaceRegistration,
} from "@/lib/workspaces-api";

// The sidebar mounts a fresh workspace menu when it collapses or expands.
// Starting that menu with an empty list makes the workspace glyph fall back
// to "Workspace unavailable" for one render, which flashes a different letter
// and tint. Keep the last successful rows at module scope so a remount paints
// the known workspace immediately and refreshes behind it.
let cachedWorkspaces: ChatWorkspaceRegistration[] | null = null;
let cachedError = "";

/**
 * The workspaces a conversation can be filed under.
 *
 * Only the user-created ones: ``system`` is a read-only configuration snapshot
 * and ``general`` is the absence of a binding, so neither is a destination. A
 * workspace is created and renamed from settings, and a conversation is moved
 * from three different surfaces (composer pill, sidebar row menu, chat header),
 * so every surface reloads on the same signal the session list uses instead of
 * each keeping its own idea of what exists.
 */
export function useChatWorkspaces() {
  const [workspaces, setWorkspaces] = useState<ChatWorkspaceRegistration[]>(
    () => cachedWorkspaces ?? [],
  );
  const [error, setError] = useState(cachedError);

  useEffect(() => {
    let alive = true;
    const refresh = () =>
      void listWorkspaces(true)
        .then((rows) => {
          const next = rows.filter((row) => row.kind === "workspace");
          cachedWorkspaces = next;
          cachedError = "";
          if (!alive) return;
          setWorkspaces(next);
          setError("");
        })
        .catch((err) => {
          const message = err instanceof Error ? err.message : String(err);
          cachedError = message;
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
