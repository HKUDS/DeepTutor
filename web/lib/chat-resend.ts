import { buildVisiblePath, type BranchMessage } from "./message-branches";

type MessageId = number | string;

interface ChatBranchMessage extends BranchMessage {
  role: "user" | "assistant" | "system";
  /** Set when this submission never reached the server (#1594): the turn
   *  left no assistant row, so the unsent user row is the retry handle. */
  failedSubmission?: boolean;
  /** A quota fallback kept the text but not enough context for safe resend. */
  failedSubmissionNeedsReview?: boolean;
  failedSubmissionNoLlmAccess?: boolean;
  orphanedFailedTurn?: { retryable: boolean };
}

/** A failed turn can be retried only while its tail is on the visible branch:
 *  either the failed assistant reply, or a user row flagged as never sent. */
export function isFailedTurnVisible<T extends ChatBranchMessage>(
  messages: T[],
  selectedBranches: Record<string, number>,
  status: string,
  isStreaming: boolean,
): boolean {
  if (isStreaming || (status !== "failed" && status !== "rejected")) return false;
  const tail = messages[messages.length - 1];
  if (tail?.role === "assistant") {
    return buildVisiblePath(messages, selectedBranches).messages.at(-1) === tail;
  }
  if (tail?.role === "user" && tail.failedSubmission &&
      !tail.failedSubmissionNeedsReview) {
    return buildVisiblePath(messages, selectedBranches).messages.at(-1) === tail;
  }
  if (tail?.role === "user" && tail.orphanedFailedTurn?.retryable) {
    return buildVisiblePath(messages, selectedBranches).messages.at(-1) === tail;
  }
  return false;
}

/** Regenerate must target the turn the learner can actually see at the tail.
 *
 *  A plain ``messages.at(-1)`` includes a hidden branch and a user row whose
 *  submission never reached the server. The backend regenerates the latest
 *  persisted turn, so acting on either would rewrite a different turn (or
 *  make an unsent row look accepted).
 */
export function canRegenerateVisibleTail<T extends ChatBranchMessage>(
  messages: T[],
  selectedBranches: Parameters<typeof buildVisiblePath>[1],
  confirmedUser?: T,
  visible = buildVisiblePath(messages, selectedBranches).messages,
): boolean {
  const tail = messages[messages.length - 1];
  // Legacy sessions can predate parent pointers: every row is a root, and
  // buildVisiblePath only walks one of them. Treat that flat shape as linear.
  const flat = messages.every(message => message.parentMessageId == null);
  const visibleTail = flat ? tail : visible[visible.length - 1];
  if (!tail || visibleTail !== tail) return false;
  // An orphaned failed turn kept its persisted user row and never got an
  // assistant reply: Resend regenerates that saved turn. It is not an unsent
  // submission, so it must stay allowed.
  if (tail.role === "user") {
    // Resend can just have confirmed the exact row on the server. React
    // still holds the optimistic copy until the pending render commits.
    return tail === confirmedUser || Boolean(tail.orphanedFailedTurn?.retryable);
  }
  if (tail.role !== "assistant" || tail.failedSubmission) return false;
  const transcript = flat ? messages : visible;
  const user = [...transcript].reverse().find(message => message.role === "user");
  return Boolean(user && !user.failedSubmission);
}

interface LocalMessage {
  id?: MessageId;
  parentMessageId?: MessageId | null;
  failedSubmissionId?: string;
}

interface RemoteMessage {
  id: MessageId;
  role: "user" | "assistant" | "system";
  content: string;
  parent_message_id?: MessageId | null;
  metadata?: Record<string, unknown>;
}

interface RemoteSession {
  status?: string | null;
  active_turns?: readonly unknown[];
  messages?: readonly RemoteMessage[];
}

type ReplayDecision =
  | { kind: "refresh" }
  | { kind: "regenerate" }
  | { kind: "reconcile_regenerate"; userId: MessageId }
  | { kind: "resend" };

function isPersistedId(id: unknown): id is MessageId {
  return (typeof id === "number" && id > 0) ||
    (typeof id === "string" && id.length > 0);
}

function sameParent(left: MessageId | null | undefined, right: MessageId | null | undefined): boolean {
  return left == null ? right == null : right != null && String(left) === String(right);
}

/** Distinguish this failed turn from an earlier completed turn in the session. */
export function decideFailedTurnReplay(
  localMessages: readonly LocalMessage[],
  lastUser: LocalMessage & { requestSnapshot: { content: string } },
  remote: RemoteSession,
): ReplayDecision {
  if (remote.active_turns?.length) return { kind: "refresh" };
  const knownIds = new Set(
    localMessages.filter((message) => isPersistedId(message.id)).map((message) => String(message.id)),
  );
  const newRows = (remote.messages ?? []).filter(
    (message) => message.role !== "system" && !knownIds.has(String(message.id)),
  );

  if (isPersistedId(lastUser.id)) {
    return newRows.length > 0 || remote.status === "completed"
      ? { kind: "refresh" }
      : { kind: "regenerate" };
  }

  if (lastUser.failedSubmissionId) {
    const rows = remote.messages ?? [];
    const ownRowIndex = rows.findIndex(
      (message) => message.role === "user" &&
        message.metadata?.client_submission_id === lastUser.failedSubmissionId,
    );
    if (ownRowIndex < 0) return { kind: "resend" };
    const ownRow = rows[ownRowIndex];
    // Regenerate operates on the server's latest user turn. Another tab may
    // have submitted a newer turn after this one's row was persisted.
    if (rows.slice(ownRowIndex + 1).some((message) => message.role === "user")) {
      return { kind: "refresh" };
    }
    return ["failed", "rejected", "cancelled"].includes(remote.status ?? "") &&
      sameParent(ownRow.parent_message_id, lastUser.parentMessageId)
      ? { kind: "reconcile_regenerate", userId: ownRow.id }
      : { kind: "refresh" };
  }

  const persistedUser = [...newRows].reverse().find((message) => message.role === "user");
  if (persistedUser) {
    return ["failed", "rejected", "cancelled"].includes(remote.status ?? "") &&
      persistedUser.content === lastUser.requestSnapshot.content &&
      sameParent(persistedUser.parent_message_id, lastUser.parentMessageId)
      ? { kind: "reconcile_regenerate", userId: persistedUser.id }
      : { kind: "refresh" };
  }
  return newRows.length > 0 ? { kind: "refresh" } : { kind: "resend" };
}
