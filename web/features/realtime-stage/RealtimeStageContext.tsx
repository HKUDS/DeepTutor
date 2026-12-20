"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { invalidateClientCache } from "@/lib/client-cache";
import { notifySessionsChanged } from "@/lib/session-events";
import { activeWorkspaceId } from "@/lib/workspace-scope";
import RealtimeCoControlPanel from "./RealtimeCoControlPanel";
import type { RealtimeSeedAttachment } from "./types";
import { unlockRealtimeAudioContext, useRealtimeStage } from "./useRealtimeStage";

export type RealtimeLaunchMode = "lesson" | "review" | "retell" | "reading";

export interface RealtimeStageLaunchRequest {
  topic?: string;
  subject?: string;
  kpId?: string;
  mode?: RealtimeLaunchMode;
  initialPrompt?: string;
  initialSandboxHtml?: string;
  initialSandboxSceneId?: string;
  sessionId?: string | null;
  workspaceId?: string;
  knowledgeBases?: string[];
  initialAttachments?: RealtimeSeedAttachment[];
  onSessionBound?: (sessionId: string) => void;
  onHistorySaved?: (sessionId: string) => void;
  onClosed?: (savedSessionId: string | null) => void;
}

interface RealtimeStageContextValue {
  isOpen: boolean;
  openRealtimeStage: (request?: RealtimeStageLaunchRequest) => void;
  closeRealtimeStage: () => void;
}

const NOOP_CONTEXT: RealtimeStageContextValue = {
  isOpen: false,
  openRealtimeStage: () => {},
  closeRealtimeStage: () => {},
};

const RealtimeStageContext =
  createContext<RealtimeStageContextValue>(NOOP_CONTEXT);

export function useRealtimeStageLauncher(): RealtimeStageContextValue {
  return useContext(RealtimeStageContext);
}

export function RealtimeStageProvider({ children }: { children: ReactNode }) {
  const [isOpen, setIsOpen] = useState(false);
  const [request, setRequest] = useState<RealtimeStageLaunchRequest | null>(
    null,
  );
  const [seedAttachments, setSeedAttachments] = useState<
    RealtimeSeedAttachment[]
  >([]);
  const boundSessionIdRef = useRef<string | null>(null);
  const requestRef = useRef<RealtimeStageLaunchRequest | null>(null);
  const closeRef = useRef<() => void>(() => {});

  useEffect(() => {
    requestRef.current = request;
  }, [request]);

  const controller = useRealtimeStage({
    enabled: isOpen,
    sessionId: request?.sessionId ?? null,
    workspaceId: request?.workspaceId || activeWorkspaceId() || "",
    knowledgeBases: request?.knowledgeBases,
    initialPrompt: request?.initialPrompt,
    initialSandboxHtml: request?.initialSandboxHtml,
    initialSandboxSceneId: request?.initialSandboxSceneId,
    initialAttachments: seedAttachments,
    onInitialAttachmentsConsumed: () => setSeedAttachments([]),
    onSessionBound: (sid) => {
      boundSessionIdRef.current = sid;
      invalidateClientCache("sessions:");
      notifySessionsChanged();
      requestRef.current?.onSessionBound?.(sid);
    },
    onHistorySaved: (sid) => {
      boundSessionIdRef.current = sid;
      invalidateClientCache("sessions:");
      notifySessionsChanged();
      requestRef.current?.onHistorySaved?.(sid);
    },
    onSessionEnded: () => {
      closeRef.current();
    },
  });

  const closeRealtimeStage = useCallback(() => {
    const savedSid = boundSessionIdRef.current || controller.boundSessionId;
    const currentReq = requestRef.current;
    setIsOpen(false);
    setRequest(null);
    setSeedAttachments([]);
    boundSessionIdRef.current = null;
    if (savedSid) {
      invalidateClientCache("sessions:");
      notifySessionsChanged();
    }
    currentReq?.onClosed?.(savedSid ?? null);
  }, [controller.boundSessionId]);

  useEffect(() => {
    closeRef.current = closeRealtimeStage;
  }, [closeRealtimeStage]);

  const openRealtimeStage = useCallback(
    (next?: RealtimeStageLaunchRequest) => {
      unlockRealtimeAudioContext();
      const normalized = next ?? {};
      boundSessionIdRef.current = normalized.sessionId ?? null;
      setRequest(normalized);
      setSeedAttachments(normalized.initialAttachments ?? []);
      setIsOpen(true);
    },
    [],
  );

  const value = useMemo<RealtimeStageContextValue>(
    () => ({
      isOpen,
      openRealtimeStage,
      closeRealtimeStage,
    }),
    [isOpen, openRealtimeStage, closeRealtimeStage],
  );

  return (
    <RealtimeStageContext.Provider value={value}>
      {children}
      {isOpen ? (
        <RealtimeCoControlPanel
          controller={controller}
          onClose={closeRealtimeStage}
          initialTopic={request?.topic}
          initialSubject={request?.subject}
          initialMode={request?.mode}
        />
      ) : null}
    </RealtimeStageContext.Provider>
  );
}
