"use client";

import dynamic from "next/dynamic";
import React, {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { invalidateClientCache } from "@/lib/client-cache";
import { notifySessionsChanged } from "@/lib/session-events";
import { unlockRealtimeAudioContext } from "./audioUnlock";
import type {
  RealtimeLaunchMode,
  RealtimeStageLaunchRequest,
} from "./types";

export type { RealtimeLaunchMode, RealtimeStageLaunchRequest };

const RealtimeStageSessionHost = dynamic(
  () => import("./RealtimeStageSessionHost"),
  { ssr: false },
);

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
  const [sessionKey, setSessionKey] = useState(0);
  const [request, setRequest] = useState<RealtimeStageLaunchRequest | null>(
    null,
  );
  const boundSessionIdRef = useRef<string | null>(null);
  const requestRef = useRef<RealtimeStageLaunchRequest | null>(null);

  const finalizeClose = useCallback((savedSid: string | null) => {
    const currentReq = requestRef.current;
    requestRef.current = null;
    setIsOpen(false);
    setRequest(null);
    boundSessionIdRef.current = null;
    if (savedSid) {
      invalidateClientCache("sessions:");
      notifySessionsChanged();
    }
    currentReq?.onClosed?.(savedSid);
  }, []);

  const closeRealtimeStage = useCallback(() => {
    finalizeClose(boundSessionIdRef.current);
  }, [finalizeClose]);

  const handleSessionBound = useCallback((sid: string) => {
    boundSessionIdRef.current = sid;
  }, []);

  const openRealtimeStage = useCallback(
    (next?: RealtimeStageLaunchRequest) => {
      unlockRealtimeAudioContext();
      const normalized = next ?? {};
      boundSessionIdRef.current = normalized.sessionId ?? null;
      requestRef.current = normalized;
      setRequest(normalized);
      setSessionKey((k) => k + 1);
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
        <RealtimeStageSessionHost
          key={sessionKey}
          request={request}
          onSessionBound={handleSessionBound}
          onRequestClose={finalizeClose}
        />
      ) : null}
    </RealtimeStageContext.Provider>
  );
}
