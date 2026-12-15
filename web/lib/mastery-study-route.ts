export interface MasteryDraftRouteGuard {
  routeKey: string;
  previousSessionId: string | null;
}

/**
 * A draft route starts while UnifiedChatContext may still expose the session
 * that was visible on the previous page. Only promote the URL after the
 * backend has bound a different session to this draft.
 */
export function isMasteryDraftSessionReady({
  guard,
  routeKey,
  sessionId,
  masteryPathId,
  pathId,
}: {
  guard: MasteryDraftRouteGuard | null;
  routeKey: string;
  sessionId: string | null;
  masteryPathId: string | null;
  pathId: string;
}): boolean {
  return Boolean(
    guard &&
    guard.routeKey === routeKey &&
    sessionId &&
    sessionId !== guard.previousSessionId &&
    masteryPathId === pathId,
  );
}

/**
 * Sending the first turn requires a committed local draft, not a server ID.
 *
 * The mode is deliberately not compared with the route's requested mode: the
 * route only seeds the draft, and the learner may switch modes (e.g. pressing
 * 复习 on an empty draft) before its first turn. Requiring the two to match
 * left the screen waiting for a session that would never load.
 */
export function isMasteryDraftSendReady(input: {
  binding: { routeKey: string; draftKey: string } | null;
  routeKey: string;
  sessionKey: string;
  workspaceMode: string | null;
  masteryPathId: string | null;
  pathId: string;
  masterySessionMode: string | null;
}): boolean {
  return Boolean(
    input.binding &&
    input.binding.routeKey === input.routeKey &&
    input.binding.draftKey === input.sessionKey &&
    input.workspaceMode === "mastery_path" &&
    input.masteryPathId === input.pathId &&
    input.masterySessionMode,
  );
}
