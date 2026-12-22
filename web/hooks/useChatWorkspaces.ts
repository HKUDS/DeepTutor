"use client";

import { useEffect, useState } from "react";
import { useWorkspaceAccount } from "./useWorkspaceAccount";
import { recoveryPrincipal } from "@/lib/recovery-principal";
import { subscribeSessionChanges } from "@/lib/session-events";
import { listWorkspaces, type ChatWorkspaceRegistration } from "@/lib/workspaces-api";

import {
  readCachedChatWorkspaces, writeCachedChatWorkspaces, workspaceCacheGeneration,
} from "@/lib/chat-workspaces-cache";

type WorkspaceList = { owner: string | null; rows: ChatWorkspaceRegistration[]; error: string };
let latestRequest = 0;

function initialList(owner: string | null): WorkspaceList {
  return { owner, rows: readCachedChatWorkspaces(owner), error: "" };
}

export function useChatWorkspaces() {
  const owner = useWorkspaceAccount();
  const [list, setList] = useState(() => initialList(owner));

  useEffect(() => {
    if (!owner) return;
    let alive = true;
    let requested = 0;
    async function refresh() {
      const request = ++latestRequest;
      const generation = workspaceCacheGeneration();
      requested = request;
      const current = () => alive && request === requested && recoveryPrincipal() === owner && generation === workspaceCacheGeneration();
      try {
        const rows = await listWorkspaces(true);
        if (!current()) return;
        const next = { owner, rows: rows.filter((row) => row.kind === "workspace"), error: "" };
        if (owner && request === latestRequest) writeCachedChatWorkspaces(owner, next.rows);
        setList(next);
      } catch (err) {
        if (current()) setList((last) => ({
          ...last,
          error: err instanceof Error ? err.message : String(err),
        }));
      }
    }
    setList(initialList(owner));
    void refresh();
    const unsubscribe = subscribeSessionChanges(refresh);
    return () => { alive = false; unsubscribe(); };
  }, [owner]);

  const visible = owner && list.owner === owner ? list : initialList(owner);
  return { workspaces: visible.rows, error: visible.error };
}
