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
  // The mode this session *arrived* in, from the `?mode=` the hand-off
  // route set. Anchored on first render: the slot's writer chose the
  // mode the destination conversation starts in, so only a reader with
  // that same starting mode may spend the opening. Learner-driven mode
  // switches mid-session must not retarget the read.
  const startingModeRef = useRef(sessionMode);
  useEffect(() => {
    if (!topicReady || hasMessages || sessionLoading || sessionError)
      return;
    const scope = masteryOpeningScope(pathId, startingModeRef.current);
    if (isStreaming || openingSentRef.current === pathId) return;
    // The slot is keyed by goal and the session mode this session *arrived*
    // in, so this screen only ever reads a hand-off written for what it
    // opens as. A message left stranded by a guard (an existing
    // conversation, a refused send) can no longer resurface in another
    // topic's conversation (#3224) — nor in this goal's next,
    // differently-moded conversation.
    const pending = consumePendingPrompt(scope);
    const opening =
      pending.trim() || masteryOpeningMessage(sessionMode, t);
    // Study mode has no automatic opening. Latch only after submitting.
    if (opening && submit(opening)) {
      openingSentRef.current = pathId;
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
