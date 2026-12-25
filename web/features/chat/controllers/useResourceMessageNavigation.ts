"use client";

import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { selectMessageBranch, type BranchMessage, type BranchSelections } from "@/lib/message-branches";

interface NavigationOptions {
  targetId: string | null;
  routeSessionId: string | null;
  loadedSessionId: string | null;
  sessionId: string | null;
  sessionKey: string;
  messages: BranchMessage[];
  selectedBranches: BranchSelections;
  mounted: boolean;
  containerRef: RefObject<HTMLDivElement | null>;
  shouldAutoScrollRef: RefObject<boolean>;
  setNavigationBranches: (key: string, owner: string, selections: BranchSelections | null) => void;
  onUnavailable: () => void;
}

/** Restore a resource's branch temporarily, then land only after its row mounts. */
export function useResourceMessageNavigation({
  targetId, routeSessionId, loadedSessionId, sessionId, sessionKey, messages,
  selectedBranches, mounted, containerRef, shouldAutoScrollRef,
  setNavigationBranches, onUnavailable,
}: NavigationOptions) {
  const owner = useId();
  const attempt = useRef<{ resolved: boolean; key: string | null } | null>(null);
  const [ready, setReady] = useState<typeof attempt.current>(null);

  useEffect(() => {
    if (targetId === null || !routeSessionId) return;
    const current = { resolved: false, key: null as string | null };
    attempt.current = current;
    return () => {
      if (attempt.current === current) attempt.current = null;
      if (current.key) setNavigationBranches(current.key, owner, null);
    };
  }, [targetId, routeSessionId, owner, setNavigationBranches]);

  useEffect(() => {
    const current = attempt.current;
    if (!current || current.resolved || targetId === null || !routeSessionId ||
        loadedSessionId !== routeSessionId || sessionId !== routeSessionId) return;
    current.resolved = true;
    const selections = selectMessageBranch(messages, selectedBranches, targetId);
    if (!selections) {
      onUnavailable();
      return;
    }
    current.key = sessionKey;
    shouldAutoScrollRef.current = false;
    setNavigationBranches(sessionKey, owner, selections);
    setReady(current);
  }, [targetId, routeSessionId, loadedSessionId, sessionId, sessionKey, messages,
    selectedBranches, owner, setNavigationBranches, shouldAutoScrollRef, onUnavailable]);

  useEffect(() => {
    if (!mounted || targetId === null || !routeSessionId || sessionId !== routeSessionId ||
        !ready || ready !== attempt.current) return;
    const container = containerRef.current;
    if (!container) return;
    let flashed: HTMLElement | null = null;
    let flashTimer: ReturnType<typeof setTimeout> | undefined;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    const observer = new MutationObserver(land);
    function land() {
      const row = Array.from(container!.querySelectorAll<HTMLElement>("[data-chat-message-id]"))
        .find(element => element.dataset.chatMessageId === targetId || element.dataset.chatMergedMessageId === targetId);
      if (!row) return;
      observer.disconnect();
      if (timeout) clearTimeout(timeout);
      shouldAutoScrollRef.current = false;
      const offset = row.getBoundingClientRect().top - container!.getBoundingClientRect().top;
      container!.scrollTo({ top: container!.scrollTop + offset - 56, behavior: "smooth" });
      row.classList.remove("turn-flash");
      void row.offsetWidth;
      row.classList.add("turn-flash");
      flashed = row;
      flashTimer = setTimeout(() => row.classList.remove("turn-flash"), 1300);
    }
    observer.observe(container, { childList: true, subtree: true });
    timeout = setTimeout(() => { observer.disconnect(); onUnavailable(); }, 5000);
    land();
    return () => {
      observer.disconnect();
      if (timeout) clearTimeout(timeout);
      if (flashTimer) clearTimeout(flashTimer);
      flashed?.classList.remove("turn-flash");
    };
  }, [targetId, routeSessionId, sessionId, ready, mounted, containerRef, shouldAutoScrollRef, onUnavailable]);
}
