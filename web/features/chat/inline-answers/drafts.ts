"use client";

import { useCallback, useEffect, useMemo } from "react";
import type { ChatState } from "../ChatStateAdapter";
import { buildVisiblePath } from "@/lib/message-branches";
import { isPersistedMessageId } from "@/lib/optimistic-id";
import { useDraftSessions, type Draft } from "./DraftProvider";
import { readAnswerAttachment, type AnswerAttachmentPayload } from "./answer-attachment";
import { inlineAnswerKey, type InlineAnswer, type InlineAnswersValue } from "./context";
import { splitAnswerMarkers } from "./markers";

const empty: ReadonlyMap<string, Draft> = new Map();

function keyOf(payload: AnswerAttachmentPayload) {
  return inlineAnswerKey(payload.question_id, payload.source_message_id);
}

export function useInlineAnswerDrafts(
  { sessionKey, messages, selectedBranches, queuedMessages }: Pick<
    ChatState, "sessionKey" | "messages" | "selectedBranches" | "queuedMessages"
  >,
  autoAttach: boolean,
  busy: boolean,
) {
  const [sessions, setSessions] = useDraftSessions();
  const drafts = sessions.get(sessionKey) ?? empty;
  const update = useCallback((change: (next: Map<string, Draft>) => void) => {
    setSessions(previous => {
      const next = new Map(previous.get(sessionKey));
      change(next);
      const result = new Map(previous);
      if (next.size) result.set(sessionKey, next);
      else result.delete(sessionKey);
      return result;
    });
  }, [sessionKey, setSessions]);

  const { visibleCards, submitted } = useMemo(() => {
    const visibleCards = new Set<string>();
    const submitted = new Map<string, InlineAnswer>();
    for (const message of buildVisiblePath(messages, selectedBranches).messages) {
      if (message.role === "assistant" && message.id != null && message.content.includes("[[answer:")) {
        for (const part of splitAnswerMarkers(message.content)) {
          if (part.type === "answer") visibleCards.add(inlineAnswerKey(part.id, message.id));
        }
      }
      if (message.role !== "user" || message.failedSubmission) continue;
      for (const attachment of message.attachments ?? []) {
        const answer = readAnswerAttachment(attachment);
        if (answer) submitted.set(keyOf(answer), { ...answer, messageId: message.id });
      }
    }
    // A queued answer is reserved until withdrawal or dispatch. It must not
    // ride along again on the next message typed during the same turn.
    for (const queued of queuedMessages ?? []) {
      for (const attachment of queued.send[1] ?? []) {
        const answer = readAnswerAttachment(attachment);
        if (answer) submitted.set(keyOf(answer), { ...answer, queuedId: queued.id });
      }
    }
    return { visibleCards, submitted };
  }, [messages, selectedBranches, queuedMessages]);

  // A socket write can still be rejected. Keep the original draft behind
  // optimistic chips until a persisted user row confirms admission.
  useEffect(() => {
    const confirmed = [...drafts.keys()].filter(key => {
      const sent = submitted.get(key);
      return isPersistedMessageId(sent?.messageId) && sent?.answer === drafts.get(key)?.answer.trim();
    });
    if (confirmed.length) update(next => {
      for (const key of confirmed) {
        if (next.get(key) === drafts.get(key)) next.delete(key);
      }
    });
  }, [drafts, submitted, update]);

  const { attached, pending } = useMemo(() => {
    const attached = new Map(submitted);
    const pending: AnswerAttachmentPayload[] = [];
    // Follow the question order, independent of which card was edited first.
    for (const key of visibleCards) {
      const draft = drafts.get(key);
      if (!draft) continue;
      const { mode, ...payload } = draft;
      const sent = submitted.get(key);
      if (sent) {
        // Resending a rejected snapshot may confirm an older answer while
        // the learner has already typed a correction.
        if (!isPersistedMessageId(sent.messageId) || sent.answer === payload.answer.trim()) continue;
        attached.delete(key);
      }
      if (mode === "excluded" || (mode === "editing" && !autoAttach)) continue;
      const answer = payload.answer.trim();
      if (!answer) continue;
      const item = { ...payload, answer };
      pending.push(item);
      // Automatic previews stay editable. Only a manual Attach collapses the card.
      if (mode === "manual") attached.set(key, item);
    }
    return { attached, pending };
  }, [autoAttach, drafts, submitted, visibleCards]);

  const value = useMemo<InlineAnswersValue>(() => ({
    attached,
    editor: {
      drafts,
      busy,
      edit: payload => update(next => {
        if (payload.answer) next.set(keyOf(payload), { ...payload, mode: "editing" });
        else next.delete(keyOf(payload));
      }),
    },
    attach: payload => update(next => {
      if (payload.answer.trim()) next.set(keyOf(payload), { ...payload, mode: "manual" });
    }),
  }), [attached, drafts, busy, update]);

  const remove = useCallback((payload: AnswerAttachmentPayload) => {
    update(next => {
      const key = keyOf(payload);
      const draft = next.get(key);
      // Removing a chip is an explicit opt-out until the next edit or Attach.
      if (draft) next.set(key, { ...draft, mode: "excluded" });
    });
  }, [update]);

  return { value, pending, remove };
}
