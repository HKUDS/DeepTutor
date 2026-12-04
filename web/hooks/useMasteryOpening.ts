"use client";

import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { consumePendingPrompt } from "@/lib/pending-prompt";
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
    if (isStreaming || openingSentRef.current === pathId) return;
    // The slot is keyed by goal, so this screen only ever reads a hand-off
    // that was written for it. A goal-bound message left stranded by a guard
    // (an existing conversation, a refused send) can no longer resurface in
    // another topic's conversation (#3224).
    const opening =
      consumePendingPrompt(masteryOpeningScope(pathId)).trim() ||
      masteryOpeningMessage(sessionMode, t);
    // Study mode has no automatic opening. Latch only after submitting.
    if (opening && submit(opening)) openingSentRef.current = pathId;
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
