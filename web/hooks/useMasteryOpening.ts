"use client";

import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { consumePendingPrompt, setPendingPrompt } from "@/lib/pending-prompt";
import {
  masteryOpeningScope,
  masteryOpeningMessage,
  type MasteryMode,
} from "@/lib/mastery-mode";

/**
 * Keep the opening pending until the route's session can accept a turn.
 *
 * ``openingMode`` is the mode the route was explicitly opened in. Only that
 * route hand-off (or a stored hand-off prompt for the current mode) may send
 * an opening on the learner's behalf; switching modes by hand only changes
 * what the next turn will be, and must not submit one.
 */
export function useMasteryOpening({
  pathId,
  topicReady,
  hasMessages,
  sessionLoading,
  sessionError,
  sessionMode,
  openingMode,
  isStreaming,
  submit,
}: {
  pathId: string;
  topicReady: boolean;
  hasMessages: boolean;
  sessionLoading: boolean;
  sessionError: string | null;
  sessionMode: MasteryMode;
  openingMode: MasteryMode | null;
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
      (openingMode === sessionMode
        ? masteryOpeningMessage(sessionMode, t)
        : "");
    // Study mode has no automatic opening. Latch only after submitting.
    if (opening && submit(opening)) {
      openingSentRef.current = scope;
    } else if (pending) {
      setPendingPrompt(pending, scope);
    }
  }, [
    hasMessages,
    openingMode,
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
