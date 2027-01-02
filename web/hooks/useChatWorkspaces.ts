"use client";

import { useCallback, useEffect } from "react";
import { useChatWorkspaceList } from "./useChatWorkspaceList";
import { useWorkspaceAccount } from "./useWorkspaceAccount";
import { recoveryPrincipal } from "@/lib/recovery-principal";
import { subscribeSessionChanges } from "@/lib/session-events";
import { listWorkspaces } from "@/lib/workspaces-api";
import { chatWorkspaceList, refreshChatWorkspaces } from "@/lib/chat-workspaces-cache";

function refresh(owner: string) {
  return refreshChatWorkspaces(owner, () => listWorkspaces(true), () => recoveryPrincipal() === owner);
}

// One listener and one request serve every mounted reader of the list.
let readers = 0;
let stopListening = () => {};

function retain(owner: string): () => void {
  if (readers++ === 0) {
    stopListening = subscribeSessionChanges(() => {
      const current = recoveryPrincipal();
      if (current) void refresh(current);
    });
    void refresh(owner);
  } else {
    const list = chatWorkspaceList();
    if (list.owner !== owner || !list.refreshing) void refresh(owner);
  }
  return () => {
    if (--readers === 0) stopListening();
  };
}

/** This account's workspaces, kept fresh while anything shows them. */
export function useChatWorkspaces() {
  const owner = useWorkspaceAccount();
  const list = useChatWorkspaceList();
  useEffect(() => (owner ? retain(owner) : undefined), [owner]);
  const retry = useCallback(() => { if (owner) void refresh(owner); }, [owner]);
  return { ...list, retry };
}
