"use client";

import React, { useEffect, useRef, useState } from "react";

import { invalidateClientCache } from "@/lib/client-cache";
import { notifySessionsChanged } from "@/lib/session-events";
import { activeWorkspaceId } from "@/lib/workspace-scope";
import RealtimeCoControlPanel from "./RealtimeCoControlPanel";
import type { RealtimeStageLaunchRequest } from "./types";
import { useRealtimeStage } from "./useRealtimeStage";

export interface RealtimeStageSessionHostProps {
  request: RealtimeStageLaunchRequest | null;
  onSessionBound: (sessionId: string) => void;
  onRequestClose: (savedSessionId: string | null) => void;
}

export default function RealtimeStageSessionHost({
  request,
  onSessionBound,
  onRequestClose,
}: RealtimeStageSessionHostProps) {
  const [seedAttachments, setSeedAttachments] = useState(
    () => request?.initialAttachments,
  );
  const requestRef = useRef<RealtimeStageLaunchRequest | null>(request);
  const boundSessionIdRef = useRef<string | null>(request?.sessionId ?? null);
  const onRequestCloseRef = useRef(onRequestClose);
  const onSessionBoundRef = useRef(onSessionBound);
  const closeFnRef = useRef<() => void>(() => {});

  useEffect(() => {
    requestRef.current = request;
  }, [request]);

  useEffect(() => {
    onRequestCloseRef.current = onRequestClose;
  }, [onRequestClose]);

  useEffect(() => {
    onSessionBoundRef.current = onSessionBound;
  }, [onSessionBound]);

  const controller = useRealtimeStage({
    enabled: true,
    sessionId: request?.sessionId ?? null,
    workspaceId: request?.workspaceId || activeWorkspaceId() || "",
    knowledgeBases: request?.knowledgeBases,
    initialPrompt: request?.initialPrompt,
    initialSandboxHtml: request?.initialSandboxHtml,
    initialSandboxSceneId: request?.initialSandboxSceneId,
    initialAttachments: seedAttachments,
    onInitialAttachmentsConsumed: () => setSeedAttachments(undefined),
    onSessionBound: (sid) => {
      boundSessionIdRef.current = sid;
      onSessionBoundRef.current(sid);
      invalidateClientCache("sessions:");
      notifySessionsChanged();
      requestRef.current?.onSessionBound?.(sid);
    },
    onHistorySaved: (sid) => {
      boundSessionIdRef.current = sid;
      onSessionBoundRef.current(sid);
      invalidateClientCache("sessions:");
      notifySessionsChanged();
      requestRef.current?.onHistorySaved?.(sid);
    },
    onSessionEnded: () => {
      closeFnRef.current();
    },
  });

  const handleClose = () => {
    const savedSid = boundSessionIdRef.current || controller.boundSessionId;
    onRequestCloseRef.current(savedSid);
  };

  useEffect(() => {
    closeFnRef.current = handleClose;
  });

  return (
    <RealtimeCoControlPanel
      controller={controller}
      onClose={handleClose}
      initialTopic={request?.topic}
      initialSubject={request?.subject}
      initialMode={request?.mode}
    />
  );
}
