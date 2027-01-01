import {
  holdResearch,
  offerWithdrawal,
  openHold,
  openResearchMarkers,
  outlineAttempts,
  removeResearchMarker,
  researchCapabilities,
  researchHolds,
  researchReceipt,
  retireResearch,
  storeResearchMarker,
  type ResearchAttempt,
  type ResearchMarker,
  type ResearchReceipt,
} from "@/lib/research-submissions";
import { hasOutlinePreview, researchRunsAfter } from "@/lib/deep-research-report";
import { isPersistedMessageId } from "@/lib/optimistic-id";
import { randomUuid } from "@/lib/random-uuid";
import type { StreamEvent } from "../model/protocol";

/** Keys into the locale files. */
export const RESEARCH_NOTICES = {
  unreachable: "Couldn't reach the server. Please check your connection and retry.",
  outlineUnsaved:
    "Research was not started because this outline is still being saved. Please try again.",
  notSaved:
    "Research was not started: this browser could not save a record of it, so a lost connection could make it run twice.",
  unprotected:
    "This server cannot prevent the same research from running twice. If the connection drops, this outline stays locked, because the server cannot tell whether its research is still running.",
  notKept:
    "Nothing was deleted: research started from this chat may still be running, and this browser could not save a record of it.",
  running: "This research is already running. It was not started again.",
  ended: "This research has already run. Review the latest result before you start it again.",
  deleted:
    "This research already ran and may have been billed, but its record was deleted. You can start it again.",
  unproven:
    "It is not known whether this research has started. It may still be running and being billed, so it was not started again.",
  unended:
    "The server lost track of this research. It may still be running and being billed, so it cannot be started again. Check again later.",
} as const;

export interface ResearchRow {
  id?: number | string;
  role: string;
  capability?: string | null;
  events?: StreamEvent[];
}

export interface ResearchSession {
  sessionId: string | null;
  workspaceId: string | null;
  isStreaming: boolean;
  messages: ResearchRow[];
}

export interface ResearchRunsHost {
  /** Undefined once the account changed or the conversation is gone. */
  session(key: string): ResearchSession | undefined;
  /** What the server has now, without touching the view. */
  look(sessionId: string): Promise<{ rows: ResearchRow[]; busy: boolean }>;
  /** Show the server's transcript, joining a live turn. Resolves to its rows,
   *  or undefined when a running view kept its own. */
  show(sessionId: string): Promise<ResearchRow[] | undefined>;
  stop(key: string, turnId: string): Promise<void>;
  notify(notice: string, tone: "info" | "error"): void;
  /** Earlier research may still be running: may this request be sent anyway?
   *  Resolves false when dismissed, or when the view it was asked in is gone. */
  confirm(key: string, request: ResearchRequest): Promise<boolean>;
}

/** The two requests that cost money again: planning an outline, running one. */
export type ResearchRequest = "outline" | "start";

/** Keys into the locale files. */
export const RESEARCH_CONFIRMATIONS = {
  outline: {
    title: "Create another research outline?",
    body: "Earlier research in this chat may still be running. Continuing will not stop it. Creating another outline may be billed, and running it may repeat the same research and be billed again. Duplicates cannot be ruled out.",
    confirm: "Create anyway",
  },
  start: {
    title: "Start more research?",
    body: "Earlier research in this chat may still be running. Continuing will not stop it. If you start this one, both may run and both may be billed. Duplicates cannot be ruled out.",
    confirm: "Start anyway",
  },
} as const satisfies Record<ResearchRequest, Record<"title" | "body" | "confirm", string>>;

export interface ResearchStart {
  marker: ResearchMarker;
  /** Whether the server takes and answers by the id. */
  recoverable: boolean;
  /** Set only for a server that allows one run per outline. */
  outlineMessageId?: number;
  /** The latest run, which the reader has seen and chose to replace. */
  restartOf?: string;
  /** Asked again right before sending, when connecting took a while. */
  stillNew(): Promise<boolean>;
}

const ACTIVE = new Set(["queued", "running", "waiting_input"]);
const CHECK_DELAYS_MS = [0, 1_000, 3_000, 8_000];

/** Only the server's word ends a run, not a failed status: a lost worker may
 *  still be going. */
const hasEnded = ({ execution_ended }: ResearchReceipt) => execution_ended === true;
const isLive = ({ turn }: ResearchReceipt) => turn !== null && ACTIVE.has(turn.status);
const settledHold = ({ turn }: ResearchReceipt) =>
  turn?.status === "completed" && turn.assistant_message_id !== null ? null : "failed";

const sameId = (a: unknown, b: unknown) => String(a) === String(b);
const has = (rows: ResearchRow[] | undefined, id: unknown) =>
  id != null && Boolean(rows?.some((row) => sameId(row.id, id)));

/** Saved runs of one outline. Rows only this tab has do not count. */
export function savedResearchRuns(rows: ResearchRow[], outlineId: string): number {
  const saved = rows.filter((row) => isPersistedMessageId(row.id));
  const index = saved.findIndex((row) => sameId(row.id, outlineId));
  return index < 0 ? 0 : researchRunsAfter(saved, index).runs;
}

/** Starts research at most once per press, and finds out what became of it. */
export function createResearchRuns(host: ResearchRunsHost) {
  const starting = new Set<string>();
  const asking = new Set<string>();
  /** Keys being looked up, with the ids to fence rather than only read. */
  const settling = new Map<
    string,
    { fence: Set<string>; stop: Set<string>; again: boolean }
  >();

  /** Ended runs the reader was shown or told about, by submission id. */
  const reviewed = new Set<string>();
  const unseen = (id: string, { turn }: ResearchReceipt, rows: ResearchRow[]) =>
    !reviewed.has(id) && !has(rows, turn?.assistant_message_id);

  /** Show a run that is going, and keep looking unless this tab follows it. */
  async function follow(key: string, sessionId: string, outlineId: string) {
    holdResearch(sessionId, outlineId, "researching");
    if (!host.session(key)?.isStreaming) await host.show(sessionId);
    return Boolean(host.session(key)?.isStreaming);
  }

  /**
   * Hold the outline by its latest run, whoever started it.
   *
   * `restartOf` is given once a new run may replace it. `waiting` is true
   * while another look could still change the answer.
   */
  async function judge(key: string, sessionId: string, outlineId: string, workspaceId: string) {
    const [latest] = await outlineAttempts(sessionId, outlineId, workspaceId);
    const local = host.session(key);
    if (!latest || !local) {
      holdResearch(sessionId, outlineId, "failed");
      return { waiting: false, notice: null, restartOf: undefined };
    }
    if (isLive(latest)) {
      const joined = await follow(key, sessionId, outlineId);
      return { waiting: !joined, notice: RESEARCH_NOTICES.running, restartOf: undefined };
    }
    const fresh = unseen(latest.submission_id, latest, local.messages);
    if (fresh) await host.show(sessionId);
    if (!hasEnded(latest)) {
      // Unrecorded, it is still held here; only a reload would ask again.
      remember(sessionId, outlineId, latest);
      holdResearch(sessionId, outlineId, "unended");
      return { waiting: false, notice: RESEARCH_NOTICES.unended, restartOf: undefined };
    }
    reviewed.add(latest.submission_id);
    holdResearch(sessionId, outlineId, settledHold(latest));
    return {
      waiting: false,
      notice: !fresh ? null
        : latest.state === "turn_deleted" ? RESEARCH_NOTICES.deleted : RESEARCH_NOTICES.ended,
      restartOf: latest.submission_id,
    };
  }

  /** Keep another device's run on record here too: once its outline is deleted,
   *  nothing else in this conversation would lead back to it. */
  function remember(sessionId: string, outlineId: string, attempt: ResearchAttempt): boolean {
    const known = openResearchMarkers(sessionId).find(
      (marker) => marker.submissionId === attempt.submission_id,
    );
    const unended = !isLive(attempt);
    if (known && Boolean(known.unended) === unended) return true;
    return storeResearchMarker({
      submissionId: attempt.submission_id, sessionId, outlineId, priorRuns: 0,
      createdAt: Date.now(), ...known, unended,
    });
  }

  /** Whether a request made now could need the reader's consent. No requests. */
  function involved(key: string): boolean {
    const session = host.session(key);
    return Boolean(session?.sessionId) && (
      openResearchMarkers(session!.sessionId!).length > 0 ||
      session!.messages.some((row) => hasOutlinePreview(row.events))
    );
  }

  /** Runs of the outlines on screen that the server cannot call ended, from
   *  any device. `recorded` is false when one could not be kept on record. */
  async function findOpenAttempts(
    { sessionId, messages }: ResearchSession, workspaceId: string,
  ): Promise<{ found: boolean; recorded: boolean }> {
    let found = false;
    let recorded = true;
    for (const row of messages) {
      if (!hasOutlinePreview(row.events) || !isPersistedMessageId(row.id)) continue;
      const outlineId = String(row.id);
      for (const attempt of await outlineAttempts(sessionId!, outlineId, workspaceId)) {
        if (hasEnded(attempt)) continue;
        found = true;
        recorded = remember(sessionId!, outlineId, attempt) && recorded;
      }
    }
    return { found, recorded };
  }

  /** Whether earlier research here may still be running. Read only. Throws
   *  when that cannot be found out: silence is not a no. */
  async function inDoubt(key: string): Promise<boolean> {
    const session = host.session(key);
    if (!session?.sessionId || !involved(key)) return false;
    const workspaceId = session.workspaceId ?? "";
    const { recovery, guard } = await researchCapabilities(workspaceId);
    for (const marker of openResearchMarkers(session.sessionId)) {
      if (!recovery) return true;
      const receipt = await researchReceipt(marker, workspaceId);
      if (receipt.state !== "retired" && !hasEnded(receipt)) return true;
    }
    return guard && (await findOpenAttempts(session, workspaceId)).found;
  }

  /** Ask before a request that may run beside earlier research. */
  async function consent(key: string, request: ResearchRequest) {
    // With a start on record the answer is no better than "maybe" anyway.
    const recorded = openResearchMarkers(host.session(key)?.sessionId ?? "").length > 0;
    const doubt = await inDoubt(key).catch(() => (recorded ? true : null));
    if (!host.session(key)) return "refused";
    if (doubt === null) {
      host.notify(RESEARCH_NOTICES.unreachable, "error");
      return "refused";
    }
    if (!doubt) return "clear";
    return (await host.confirm(key, request)) && host.session(key) ? "confirmed" : "refused";
  }

  const holdUnlessLive = (key: string, marker: ResearchMarker) => {
    if (host.session(key)?.isStreaming) return;
    // It may have been settled, or dropped unsent, while the server was asked.
    const open = openResearchMarkers(marker.sessionId);
    if (!open.some(({ submissionId }) => submissionId === marker.submissionId)) return;
    holdResearch(marker.sessionId, marker.outlineId, openHold(marker));
  };

  /** True once nothing is left to find out about this start. */
  async function apply(
    key: string,
    marker: ResearchMarker,
    receipt: ResearchReceipt,
    { stop = false, refused = false, guard = false, workspaceId = "" } = {},
  ): Promise<boolean> {
    const { sessionId, outlineId } = marker;
    const { state, turn } = receipt;
    if (state === "unknown" || state === "reserved") {
      holdUnlessLive(key, marker);
      offerWithdrawal(sessionId, outlineId, researchHolds(sessionId)[outlineId] === "unconfirmed");
      return false;
    }
    if (turn && isLive(receipt)) {
      // Its marker stays until it ends: another reload must find it again.
      const joined = await follow(key, sessionId, outlineId);
      if (stop) await host.stop(key, turn.id);
      return joined && !stop;
    }
    if (state !== "retired" && !hasEnded(receipt)) {
      // Locked for good, and so is its marker: only the server can end it.
      if (unseen(marker.submissionId, receipt, host.session(key)?.messages ?? [])) {
        await host.show(sessionId);
      }
      if (!marker.unended) storeResearchMarker({ ...marker, unended: true });
      holdResearch(sessionId, outlineId, "unended");
      return true;
    }
    if (refused && guard && state === "retired") {
      // It may have been refused for a run this tab does not know of.
      const { waiting, notice } = await judge(key, sessionId, outlineId, workspaceId);
      if (notice) host.notify(notice, "info");
      removeResearchMarker(marker);
      return !waiting;
    }
    const answer = turn?.assistant_message_id ?? null;
    const known = answer !== null && has(host.session(key)?.messages, answer);
    // A refusal's own row gives the server's reason; any other local row
    // would go on saying that the run may still be going.
    if (!known && !(refused && state === "retired")) {
      const shown = await host.show(sessionId);
      // Not on screen yet, so the marker is still the only trace of it.
      if (answer !== null && !has(shown, answer)) return false;
    }
    removeResearchMarker(marker);
    if (state !== "retired") reviewed.add(marker.submissionId);
    if (state === "turn_deleted") host.notify(RESEARCH_NOTICES.deleted, "info");
    holdResearch(sessionId, outlineId, settledHold(receipt));
    return true;
  }

  /**
   * A server that cannot be asked by id. It never proves how a start ended: a
   * refusal can follow admission, and one more saved run can be another tab's.
   * So the marker stays, and the transcript only speaks for what it shows.
   */
  async function applyTranscript(key: string, marker: ResearchMarker): Promise<boolean> {
    const { sessionId, outlineId } = marker;
    const { rows, busy } = await host.look(sessionId);
    const answered = savedResearchRuns(rows, outlineId) > marker.priorRuns;
    if (busy || answered) await host.show(sessionId);
    holdUnlessLive(key, marker);
    // Enough looking, not enough knowing.
    return answered && !busy;
  }

  /**
   * Look up every open start of a conversation. Never sends one.
   *
   * `fence` names a start the server refused, `stop` one the reader stopped:
   * neither may begin any more, and a stopped one that did begin is cancelled.
   */
  async function settle(
    key: string,
    ids: { fence?: string; stop?: string } = {},
  ): Promise<void> {
    const joined = settling.get(key);
    const wanted = joined ?? {
      fence: new Set<string>(), stop: new Set<string>(), again: false,
    };
    if (ids.fence) wanted.fence.add(ids.fence);
    if (ids.stop) wanted.stop.add(ids.stop);
    if (joined) {
      joined.again = true;
      return;
    }
    settling.set(key, wanted);
    try {
      do {
        wanted.again = false;
        await lookUp(key, wanted);
      } while (wanted.again && host.session(key));
    } finally {
      settling.delete(key);
    }
  }

  /** False when the server did not answer at the last look. */
  async function lookUp(
    key: string,
    wanted: { fence: Set<string>; stop: Set<string> },
    delays = CHECK_DELAYS_MS,
  ): Promise<boolean> {
    let answered = true;
    for (const delay of delays) {
      answered = true;
      await new Promise((resolve) => setTimeout(resolve, delay));
      const session = host.session(key);
      if (!session?.sessionId) return answered;
      const open = openResearchMarkers(session.sessionId);
      let waiting = false;
      for (const marker of open) {
        const id = marker.submissionId;
        try {
          const workspaceId = session.workspaceId ?? "";
          const stop = wanted.stop.has(id);
          const refused = wanted.fence.has(id);
          const { recovery, guard } = await researchCapabilities(workspaceId);
          const settled = !recovery
            ? await applyTranscript(key, marker)
            : await apply(
                key,
                marker,
                await (stop || refused ? retireResearch : researchReceipt)(
                  marker, workspaceId,
                ),
                { stop, refused, guard, workspaceId },
              );
          waiting ||= !settled;
        } catch {
          // No answer is not an answer.
          holdUnlessLive(key, marker);
          waiting = true;
          answered = false;
        }
        if (!host.session(key)) return answered;
      }
      // Two tabs can have sent one each: settling one does not settle the other.
      for (const marker of openResearchMarkers(session.sessionId)) {
        const hold = researchHolds(session.sessionId)[marker.outlineId];
        if (!hold || hold === "failed") holdUnlessLive(key, marker);
      }
      const unmarked = await judgeUnmarked(key, session);
      waiting ||= unmarked.waiting;
      answered &&= unmarked.answered;
      if (!waiting) break;
    }
    return answered;
  }

  /** A run joined from elsewhere has no marker here to say when it ends. */
  async function judgeUnmarked(key: string, session: ResearchSession) {
    const sessionId = session.sessionId!;
    const workspaceId = session.workspaceId ?? "";
    let waiting = false;
    let answered = true;
    for (const [outlineId, hold] of Object.entries(researchHolds(sessionId))) {
      if (hold !== "researching" && hold !== "unended") continue;
      if (openResearchMarkers(sessionId).some((marker) => marker.outlineId === outlineId)) continue;
      try {
        if (!(await researchCapabilities(workspaceId)).guard) continue;
        waiting = (await judge(key, sessionId, outlineId, workspaceId)).waiting || waiting;
      } catch {
        waiting = true;
        answered = false;
      }
    }
    return { waiting, answered };
  }

  async function begin(
    key: string,
    outline: unknown,
    send: (start: ResearchStart) => Promise<boolean>,
  ): Promise<boolean> {
    const session = host.session(key);
    const sessionId = session?.sessionId;
    if (!session || !sessionId) {
      host.notify(RESEARCH_NOTICES.outlineUnsaved, "error");
      return false;
    }
    const refuse = (notice: string, outlineId: string) => {
      giveBack(outlineId);
      host.notify(notice, "error");
      return false;
    };
    /** Settled or not, the editor must not be left waiting for a run. */
    const giveBack = (outlineId: string) => {
      const open = openResearchMarkers(sessionId).filter(
        (marker) => marker.outlineId === outlineId,
      );
      const unknown = open.find((marker) => marker.unended) ?? open[0];
      holdResearch(sessionId, outlineId, unknown ? openHold(unknown) : "failed");
    };
    if (!isPersistedMessageId(outline)) {
      const rows = await host.show(sessionId).catch(() => undefined);
      const saved = rows?.findLast((row) => hasOutlinePreview(row.events));
      return refuse(RESEARCH_NOTICES.outlineUnsaved, String(saved?.id ?? outline));
    }
    const outlineId = String(outline);
    const workspaceId = session.workspaceId ?? "";
    const seen = session.messages;
    const priorRuns = savedResearchRuns(seen, outlineId);
    /** Whatever ran since this view was loaded is shown instead of repeated. */
    const alreadyRan = async () => {
      const { rows } = await host.look(sessionId);
      if (savedResearchRuns(rows, outlineId) <= priorRuns) return false;
      await host.show(sessionId);
      // Shown only if that run left no report; the editor waits for a verdict.
      giveBack(outlineId);
      host.notify(RESEARCH_NOTICES.ended, "info");
      return true;
    };

    // Said to be in doubt, with no record left to look it up or withdraw it.
    const index = seen.findIndex((row) => sameId(row.id, outlineId));
    const claimed = researchHolds(sessionId)[outlineId] ??
      (index < 0 ? "editing" : researchRunsAfter(seen, index).status);
    const recorded = openResearchMarkers(sessionId).some(
      (marker) => marker.outlineId === outlineId,
    );
    if (!recorded && (claimed === "unconfirmed" || claimed === "unended")) {
      holdResearch(sessionId, outlineId, claimed);
      host.notify(RESEARCH_NOTICES[claimed === "unended" ? "unended" : "unproven"], "error");
      return false;
    }

    let recoverable: boolean;
    let guarded: boolean;
    let restartOf: string | undefined;
    try {
      ({ recovery: recoverable, guard: guarded } = await researchCapabilities(workspaceId));
      // Such a server can neither withdraw the last start nor say how it ended,
      // and the reader's consent would prove neither.
      if (!recoverable && recorded) {
        await host.show(sessionId);
        return refuse(RESEARCH_NOTICES.unproven, outlineId);
      }
      for (const marker of openResearchMarkers(sessionId)) {
        if (marker.outlineId !== outlineId) continue;
        const receipt = await (marker.unended ? researchReceipt : retireResearch)(
          marker,
          workspaceId,
        );
        if (!host.session(key)) return false;
        const ran = receipt.state !== "retired";
        const fresh = ran && unseen(marker.submissionId, receipt, seen);
        const settled = await apply(key, marker, receipt);
        if (isLive(receipt)) {
          host.notify(RESEARCH_NOTICES.running, "info");
          return false;
        }
        if (ran && !hasEnded(receipt)) return refuse(RESEARCH_NOTICES.unended, outlineId);
        if (!settled) return refuse(RESEARCH_NOTICES.unreachable, outlineId);
        if (fresh) {
          // The reader pressed Start without knowing this. They decide again.
          if (receipt.state === "bound") host.notify(RESEARCH_NOTICES.ended, "info");
          return false;
        }
      }
      if (guarded) {
        const verdict = await judge(key, sessionId, outlineId, workspaceId);
        if (verdict.notice) {
          host.notify(verdict.notice, "info");
          return false;
        }
        restartOf = verdict.restartOf;
      }
      if (await alreadyRan()) return false;
    } catch {
      return refuse(RESEARCH_NOTICES.unreachable, outlineId);
    }
    // This outline is settled by now. Research on another one may not be, and
    // that is the reader's choice to make.
    const answer = await consent(key, "start");
    // The account can change while the server or the reader is asked.
    if (!host.session(key)) return false;
    if (answer === "refused") {
      giveBack(outlineId);
      return false;
    }
    if (answer === "confirmed") {
      // The dialog may have been open for long; a guard sees this by itself.
      try {
        if (!guarded && (await alreadyRan())) return false;
      } catch {
        return refuse(RESEARCH_NOTICES.unreachable, outlineId);
      }
    }
    const marker: ResearchMarker = {
      submissionId: randomUuid(), sessionId, outlineId, priorRuns, createdAt: Date.now(),
    };
    if (!storeResearchMarker(marker)) {
      removeResearchMarker(marker);
      return refuse(RESEARCH_NOTICES.notSaved, outlineId);
    }
    if (!guarded) host.notify(RESEARCH_NOTICES.unprotected, "info");
    holdResearch(sessionId, outlineId, null);
    let ranMeanwhile = false;
    // Should it throw, the marker stays: whether it was sent is then unknown.
    const sent = await send({
      marker,
      recoverable,
      ...(guarded ? { outlineMessageId: Number(outlineId), restartOf } : {}),
      // Unanswered here means unsent: the start is still ours to drop.
      stillNew: () => alreadyRan().then((ran) => !(ranMeanwhile = ran), () => false),
    }).catch(() => null);
    if (sent === null) {
      giveBack(outlineId);
      return false;
    }
    // It never left this tab, so there is nothing to look up.
    if (!sent) {
      removeResearchMarker(marker);
      // The view was busy starting this one, so it kept its own rows until now.
      if (ranMeanwhile) await host.show(sessionId).catch(() => undefined);
      giveBack(outlineId);
    }
    return sent;
  }

  return {
    settle,
    /**
     * One look, asked for by the reader. It sends no research. Withdrawing
     * fences the outline's starts that the server has not admitted, the only
     * proof that they will not run; an admitted one is reported as it is.
     */
    async inquire(inquiry: "recheck" | "withdraw", key: string, outlineId: string): Promise<void> {
      const fence = inquiry === "recheck" ? [] :
        openResearchMarkers(host.session(key)?.sessionId ?? "")
          .filter((marker) => marker.outlineId === outlineId && !marker.unended)
          .map((marker) => marker.submissionId);
      if (!(await lookUp(key, { fence: new Set(fence), stop: new Set() }, [0]))) {
        throw new Error("Research status unavailable");
      }
    },
    involved,
    /** Before a request for a new outline. False means: send nothing. */
    async allowOutline(key: string): Promise<boolean> {
      if (!involved(key)) return true;
      if (asking.has(key)) return false;
      asking.add(key);
      try {
        return (await consent(key, "outline")) !== "refused";
      } finally {
        asking.delete(key);
      }
    },
    /** Before a turn is deleted, with it perhaps the only way to a run that
     *  may still be going. False means: do not delete. */
    async keepRecord(key: string): Promise<boolean> {
      try {
        const session = host.session(key);
        if (!session?.sessionId) return false;
        const workspaceId = session.workspaceId ?? "";
        // Without this list, what this browser recorded is all there is.
        if (!(await researchCapabilities(workspaceId)).guard) return true;
        if ((await findOpenAttempts(session, workspaceId)).recorded) return true;
        host.notify(RESEARCH_NOTICES.notKept, "error");
      } catch {
        host.notify(RESEARCH_NOTICES.unreachable, "error");
      }
      return false;
    },
    /** Resolves false when nothing was sent; the reader has been told why. */
    async start(
      key: string,
      outline: unknown,
      send: (start: ResearchStart) => Promise<boolean>,
    ): Promise<boolean> {
      if (starting.has(key)) return false;
      starting.add(key);
      try {
        return await begin(key, outline, send);
      } finally {
        starting.delete(key);
      }
    },
  };
}
