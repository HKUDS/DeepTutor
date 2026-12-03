/**
 * CoCo: reopening an episode continues its last companion conversation.
 *
 * Upstream opens a blank conversation every time a collection is entered
 * (old ones are only reachable from the folder page). For a child rewatching
 * an episode, the questions she already asked belong next to the video, so
 * the workspace resumes the latest conversation that was about the open
 * episode. The "new conversation" button still gives a blank one: it leaves
 * a one-shot flag that the next boot consumes instead of resuming.
 */
import type { ReadingConversation } from "@/lib/reading-workspace-api";
import { browserStorage } from "@/shared/storage";

const FRESH_KEY_PREFIX = "coco:reading-fresh:";

/** Latest conversation started on `materialId`, or null to start fresh. */
export function pickResumeConversation(
  conversations: readonly ReadingConversation[],
  materialId: string | null | undefined,
): string | null {
  if (!materialId) return null;
  const latest = conversations
    .filter((row) => row.active_material_id === materialId)
    .reduce<ReadingConversation | null>(
      (best, row) => (!best || row.updated_at > best.updated_at ? row : best),
      null,
    );
  return latest?.session_id ?? null;
}

/** Mark that the next entry into `workspaceId` must start a blank conversation. */
export function requestFreshConversation(workspaceId: string): void {
  try {
    browserStorage.writeRaw("session", FRESH_KEY_PREFIX + workspaceId, "1");
  } catch {
    // Storage unavailable (private mode): the next entry resumes instead.
  }
}

/** True once after `requestFreshConversation(workspaceId)`. */
export function consumeFreshConversation(workspaceId: string): boolean {
  try {
    const key = FRESH_KEY_PREFIX + workspaceId;
    const requested = browserStorage.readRaw("session", key) === "1";
    if (requested) browserStorage.removeRaw("session", key);
    return requested;
  } catch {
    return false;
  }
}
