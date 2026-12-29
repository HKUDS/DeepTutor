"use client";

import { useSyncExternalStore } from "react";
import { useWorkspaceAccount } from "./useWorkspaceAccount";
import {
  chatWorkspaceList, EMPTY_WORKSPACE_LIST, subscribeChatWorkspaces,
} from "@/lib/chat-workspaces-cache";

/** Observe this account's shared workspace list without fetching it. */
export function useChatWorkspaceList() {
  const owner = useWorkspaceAccount();
  const list = useSyncExternalStore(subscribeChatWorkspaces, chatWorkspaceList, () => EMPTY_WORKSPACE_LIST);
  const { rows, loaded, refreshing, error } = owner && list.owner === owner ? list : EMPTY_WORKSPACE_LIST;
  const pending = refreshing || (!loaded && !error);
  return {
    workspaces: rows,
    error,
    /** An answer is still due: an id missing from the rows is not known to be gone. */
    pending,
    /** What to call a selected workspace that is not in the rows. */
    missingLabel: pending ? "Loading…" : error ? "Failed to load workspaces" : "Workspace unavailable",
  };
}
