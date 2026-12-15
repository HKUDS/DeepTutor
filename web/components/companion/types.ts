/** Shared UI types for the companion surface. */

export type ChatRole = "user" | "assistant";

/**
 * A single row in the companion conversation. User rows are always present
 * (optimistically, before the request); assistant rows appear only when the
 * server returns a `content` event. A failed user row stays in the list with
 * `failed`/`error` so the user can retry it.
 */
export interface CompanionChatMessage {
  id: string;
  role: ChatRole;
  content: string;
  /** User row whose turn failed (no reply). Drives the retry affordance. */
  failed?: boolean;
  /** Human-readable error text for a failed user row. */
  error?: string;
}
