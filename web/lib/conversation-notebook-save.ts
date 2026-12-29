/** Build the shared notebook payload for transcript-based workspaces. */

import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { buildVisiblePath, isTranscriptMessage, type BranchSelections } from "@/lib/message-branches";
import { isPersistedMessageId } from "@/lib/optimistic-id";

/** Why a message is not an ordinary, settled part of the conversation. */
export type NotebookMessageStatus =
  /** The server never accepted it. */
  | "unsent"
  /** It may have reached the server; nobody knows. */
  | "unconfirmed"
  /** Its turn is still starting or being written. */
  | "pending"
  /** The reply failed or was stopped, so its text is partial. */
  | "incomplete";

interface SavableMessage {
  content: string;
  status?: NotebookMessageStatus;
}

/** Whether the learner may put this message in a record at all. */
export function canSaveMessage({ content, status }: SavableMessage): boolean {
  return Boolean(content.trim()) && (!status || status === "incomplete");
}

/** Whether it is included without being picked by hand. */
export function isSavedByDefault(message: SavableMessage): boolean {
  return canSaveMessage(message) && !message.status;
}

export interface ConversationNotebookSaveOptions {
  source: string;
  fallbackTitle: string;
  activeCapability: string | null;
  language: string;
  sessionId: string | null;
  /** Limits the record to the branch on screen; every branch when omitted. */
  selectedBranches?: BranchSelections;
  isStreaming?: boolean;
}

const ENDED_EARLY = ["failed", "rejected", "cancelled"];

function messageStatus(
  message: MessageItem,
  messages: MessageItem[],
  live: MessageItem | undefined,
): NotebookMessageStatus | undefined {
  if (message.role === "user") {
    if (message.failedSubmission) {
      return message.failedSubmissionUnconfirmed ? "unconfirmed" : "unsent";
    }
    // A retry clears `failedSubmission` while its request is in flight, so an
    // unsaved row counts as settled only once a finished reply follows it.
    if (message.id === undefined || isPersistedMessageId(message.id)) {
      return undefined;
    }
    const reply = messages.find((row) => row.parentMessageId === message.id);
    return !reply || reply === live ? "pending" : undefined;
  }
  if (message === live) return "pending";
  const endedEarly = message.events?.some(
    ({ type, metadata }) =>
      (type === "error" && Boolean(metadata?.turn_terminal)) ||
      (type === "done" && ENDED_EARLY.includes(String(metadata?.status))),
  );
  return endedEarly ? "incomplete" : undefined;
}

/**
 * Chat, Mastery Study, and Immersive Reading all save the same selectable
 * transcript record. Keep the payload contract here so restoring the action
 * on a workspace cannot create a subtly different notebook record (#1182).
 */
export function buildConversationNotebookSave(
  messages: MessageItem[],
  options: ConversationNotebookSaveOptions,
) {
  const tail = messages.at(-1);
  const live =
    options.isStreaming && tail?.role === "assistant" ? tail : undefined;
  const shown = options.selectedBranches
    ? buildVisiblePath(messages, options.selectedBranches).messages
    : messages.filter(isTranscriptMessage);
  const modalMessages = shown.map((message) => {
    const status = messageStatus(message, messages, live);
    return {
      role: message.role,
      content: message.content,
      capability: message.capability,
      ...(status ? { status } : {}),
    };
  });
  const savable = modalMessages.filter(canSaveMessage);
  if (!savable.length) return { modalMessages, payload: null };

  const title =
    savable
      .find((message) => message.role === "user")
      ?.content.trim()
      .slice(0, 80) || options.fallbackTitle;

  return {
    modalMessages,
    payload: {
      recordType: "chat" as const,
      title,
      // The modal rebuilds these from the learner's selected messages.
      userQuery: "",
      output: "",
      metadata: {
        source: options.source,
        capability: options.activeCapability || options.source,
        ui_language: options.language,
        session_id: options.sessionId,
        total_message_count: savable.length,
      },
    },
  };
}
