import { buildResumeTurn } from "@/contracts/parse/turn-command";

interface IdleTurnRecoveryInput {
  isStreaming: boolean;
  hasPendingUserInput: boolean;
  activeTurnId: string | null;
  lastSeq: number;
  updatedAt: number;
  now: number;
  idleTimeoutMs: number;
}

export type IdleTurnRecoveryDecision =
  | { kind: "none" }
  | { kind: "resubscribe"; message: ReturnType<typeof buildResumeTurn> }
  | { kind: "reconcile" };

/**
 * Decide what the client-side idle watchdog should do.
 *
 * A quiet WebSocket is not proof that a server turn failed. Long research
 * tool calls can legitimately emit nothing for several minutes, and the
 * backend keeps the turn alive when a browser briefly disconnects. When a
 * server turn id is known, re-subscribe from the last received sequence so
 * buffered events (including a missed terminal event) are replayed.
 */
export function decideIdleTurnRecovery(
  input: IdleTurnRecoveryInput,
): IdleTurnRecoveryDecision {
  if (!input.isStreaming || input.hasPendingUserInput) return { kind: "none" };
  if (input.now - input.updatedAt <= input.idleTimeoutMs) {
    return { kind: "none" };
  }
  if (!input.activeTurnId) return { kind: "reconcile" };
  return {
    kind: "resubscribe",
    message: buildResumeTurn({
      turnId: input.activeTurnId,
      afterSeq: input.lastSeq,
    }),
  };
}

/**
 * Whether a stored `running` status still describes a live turn.
 *
 * The backend sets a session's status to `running` when a turn starts and
 * clears it when the turn reaches a terminal state. A process that dies
 * mid-turn — a crash, a restart, a killed dev server — never gets to clear
 * it, so the row keeps saying `running` forever. Opening such a session used
 * to put the whole surface into "answering": the composer showed Stop instead
 * of Send, so the learner could not say anything, and nothing was streaming
 * for them to stop. The idle watchdog could not rescue it either, because
 * loading a session stamps `updatedAt` with the load time, which makes a
 * four-day-old turn look freshly active on every tick.
 *
 * Recency is what separates the two cases. A turn that really is running was
 * touched moments ago — the same signal the idle watchdog already trusts, so
 * this reuses its window (Settings › Network) rather than inventing a second
 * notion of "too quiet". Past that window, the status is stale bookkeeping
 * rather than a live turn, and the honest local answer is `idle`: we do not
 * know whether it finished or failed, only that it is not happening now.
 */
export function resolveLoadedRunStatus<T extends string>(
  status: T,
  lastActivityAt: number,
  now: number,
  idleTimeoutMs: number,
): T | "idle" {
  if (status !== "running") return status;
  // No usable timestamp: trust the server rather than guessing.
  if (!Number.isFinite(lastActivityAt) || lastActivityAt <= 0) return status;
  if (now - lastActivityAt <= idleTimeoutMs) return status;
  return "idle";
}

/** Keep a loaded turn cursor only when the loader actually subscribes to it.
 *
 *  ``active_turns`` can lag behind the session row (a crashed worker, a
 *  rolled-back turn). A cursor kept on an idle session is worse than no
 *  cursor: the next send asks the transport to ``resume_from`` a dead turn,
 *  replaying its old events into the new message. Parked (``waiting_input``)
 *  turns are the one non-running case whose stream still exists.
 */
export function loadedActiveTurnId(
  loadedStatus: string,
  activeTurnId: string | null | undefined,
): string | null {
  if (loadedStatus !== "running" && loadedStatus !== "waiting_input") {
    return null;
  }
  return activeTurnId || null;
}

export interface RemoteRunSnapshot {
  status?: string | null;
  active_turns?: ReadonlyArray<{ status?: string | null }> | null;
}

/**
 * Whether the server still owns a live or parked turn for this session.
 *
 * A browser tab that survived a backend restart can keep its in-memory
 * session `running` forever: the sidebar then mounts a live orb that burns a
 * core and the composer offers Stop for a turn the server no longer has.
 * Server detail is the authority; an unlabelled active-turn row is treated
 * as live so an uncertain snapshot never clears real work.
 */
export function remoteHasLiveTurn(remote: RemoteRunSnapshot): boolean {
  const status = String(remote.status || "").trim().toLowerCase();
  if (status === "running" || status === "waiting_input") return true;
  return (remote.active_turns ?? []).some((turn) => {
    const turnStatus = String(turn?.status || "").trim().toLowerCase();
    return !turnStatus || turnStatus === "running" || turnStatus === "waiting_input";
  });
}

/**
 * Project runtime ``running`` entries onto the server's session list.
 *
 * A session whose server row says it is no longer running must not keep an
 * animated sidebar mark just because this tab's reducer never received the
 * terminal event. Sessions absent from the server snapshot (a just-created
 * session not yet listed) keep their live mark until the next snapshot.
 */
export function reconcileLiveSessionIds(
  runtimeStatuses: Record<string, unknown> | null | undefined,
  sessions: ReadonlyArray<{ session_id?: string | null; status?: string | null }>,
): Set<string> {
  const serverStatus = new Map<string, string>();
  for (const session of sessions) {
    const id = String(session?.session_id || "");
    if (!id) continue;
    serverStatus.set(id, String(session?.status || "").trim().toLowerCase());
  }
  const live = new Set<string>();
  for (const id of Object.keys(runtimeStatuses ?? {})) {
    const status = serverStatus.get(id);
    if (!status) {
      live.add(id);
      continue;
    }
    if (status === "running" || status === "waiting_input") live.add(id);
  }
  return live;
}
