"use client";

import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { consumePendingPrompt, setPendingPrompt } from "@/lib/pending-prompt";
import {
  masteryOpeningScope,
  masteryOpeningMessage,
  type MasteryMode,
} from "@/lib/mastery-mode";

/** Keep the opening pending until the route's session can accept a turn. */
export function useMasteryOpening({
  pathId,
  topicReady,
  hasMessages,
  sessionLoading,
  sessionError,
  sessionMode,
  isStreaming,
  submit,
}: {
  pathId: string;
  topicReady: boolean;
  hasMessages: boolean;
  sessionLoading: boolean;
  sessionError: string | null;
  sessionMode: MasteryMode;
  isStreaming: boolean;
  submit: (content: string) => boolean;
}) {
  const { t } = useTranslation();
  const openingSentRef = useRef("");
  useEffect(() => {
    if (!topicReady || hasMessages || sessionLoading || sessionError)
      return;
    const scope = masteryOpeningScope(pathId, sessionMode);
    if (isStreaming || openingSentRef.current === scope) return;
    const pending = consumePendingPrompt(scope);
    const opening =
      pending.trim() ||
      masteryOpeningMessage(sessionMode, t);
    // Study mode has no automatic opening. Latch only after submitting.
    if (opening && submit(opening)) {
      openingSentRef.current = scope;
    } else if (pending) {
      setPendingPrompt(pending, scope);
    }
  }, [
    hasMessages,
    pathId,
    sessionError,
    sessionLoading,
    sessionMode,
    isStreaming,
    submit,
    t,
    topicReady,
  ]);
}
