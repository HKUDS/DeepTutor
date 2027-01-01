/**
 * What this browser remembers about research it asked for, and what the server
 * says became of it.
 *
 * "Start Research" writes no user row, so after a lost connection or a reload
 * the transcript cannot say whether it began. A marker is stored before each
 * start and answers by its own id. Markers only aid recovery in this browser:
 * they are not a lock, and nothing here ever repeats a request.
 */

import { apiFetch, apiUrl } from "@/lib/api";
import { withClientCache } from "@/lib/client-cache";
import { recoveryPrincipal } from "@/lib/recovery-principal";
import { scopedUrl } from "@/lib/workspace-scope";
import { browserStorage } from "@/shared/storage";

export interface ResearchMarker {
  submissionId: string;
  sessionId: string;
  outlineId: string;
  createdAt: number;
  /** Saved runs of this outline when it was sent; one more is its answer on a
   *  server that cannot be asked by id. */
  priorRuns: number;
  /** The server started it and lost track of it. Survives a reload, so the
   *  outline is never offered back while the server is asked again. */
  unended?: boolean;
}

const VERSION = 1;
const ROOT = "deeptutor.researchSubmissions.owner.";

/** Null until the account is known: one reader's research is never another's. */
function ownerPrefix(): string | null {
  const principal = recoveryPrincipal();
  return principal === null ? null : `${ROOT}${encodeURIComponent(principal)}.`;
}

const sessionPrefix = (owner: string, sessionId: string) =>
  `${owner}${encodeURIComponent(sessionId)}:`;

const markerKey = (owner: string, marker: ResearchMarker) =>
  sessionPrefix(owner, marker.sessionId) +
  `${encodeURIComponent(marker.outlineId)}:${encodeURIComponent(marker.submissionId)}`;

function parseMarker(raw: string | null): ResearchMarker | null {
  try {
    const { version, ...marker } = JSON.parse(raw ?? "null") as ResearchMarker & {
      version: number;
    };
    return version === VERSION &&
      [marker.submissionId, marker.sessionId, marker.outlineId].every(
        (id) => typeof id === "string" && id !== "",
      )
      ? marker
      : null;
  } catch {
    return null;
  }
}

/** False when it cannot be read back: the start must then not be sent. */
export function storeResearchMarker(marker: ResearchMarker): boolean {
  const owner = ownerPrefix();
  if (owner === null) return false;
  const key = markerKey(owner, marker);
  const raw = JSON.stringify({ version: VERSION, ...marker });
  return (
    browserStorage.writeRaw("local", key, raw) &&
    browserStorage.readRaw("local", key) === raw
  );
}

/** Starts of this conversation whose outcome is not known yet, oldest first. A
 *  reader who goes on regardless settles nothing, so theirs stay as well. */
export function openResearchMarkers(sessionId: string): ResearchMarker[] {
  const owner = ownerPrefix();
  if (owner === null) return [];
  return browserStorage
    .listRaw("local", sessionPrefix(owner, sessionId))
    .flatMap(([key, raw]) => {
      const marker = parseMarker(raw);
      return marker && key === markerKey(owner, marker)
        ? [marker]
        : [];
    })
    .sort((a, b) => a.createdAt - b.createdAt);
}

export function removeResearchMarker(marker: ResearchMarker): void {
  const owner = ownerPrefix();
  if (owner !== null) browserStorage.removeRaw("local", markerKey(owner, marker));
}

/** For a conversation that was deleted for good, not one merely out of reach. */
export function clearResearchMarkers(sessionId: string): void {
  const owner = ownerPrefix();
  if (owner === null) return;
  for (const [key] of browserStorage.listRaw("local", sessionPrefix(owner, sessionId))) {
    browserStorage.removeRaw("local", key);
  }
}

/** The marker another tab just stored or removed, by its storage event. */
export function changedResearchMarker(event: StorageEvent): ResearchMarker | null {
  const owner = ownerPrefix();
  if (owner === null || !event.key?.startsWith(owner)) return null;
  return parseMarker(event.newValue ?? event.oldValue);
}

// ── What the outline shows while a start is in doubt ────────────────────────

/** `failed` means settled: it did not start, or it ended without a report. */
export type ResearchHold = "unconfirmed" | "unended" | "researching" | "failed";
type Holds = Readonly<Record<string, ResearchHold>>;

const NO_HOLDS: Holds = {};
const holds = new Map<string, Holds>();
const listeners = new Set<() => void>();

export const researchHolds = (sessionId: string | null | undefined): Holds =>
  (sessionId && holds.get(sessionId)) || NO_HOLDS;

export function subscribeResearchHolds(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function holdResearch(
  sessionId: string,
  outlineId: string,
  hold: ResearchHold | null,
): void {
  if (hold !== "unconfirmed") offerWithdrawal(sessionId, outlineId, false);
  const current = researchHolds(sessionId);
  if ((current[outlineId] ?? null) === hold) return;
  const { [outlineId]: _previous, ...rest } = current;
  holds.set(sessionId, hold ? { ...rest, [outlineId]: hold } : rest);
  listeners.forEach((listener) => listener());
}

/** Hold every outline with an unknown start, before its transcript is shown. */
export function holdOpenResearch(sessionId: string): boolean {
  const open = openResearchMarkers(sessionId);
  for (const marker of open) {
    if (researchHolds(sessionId)[marker.outlineId] !== "researching") {
      holdResearch(sessionId, marker.outlineId, openHold(marker));
    }
  }
  return open.length > 0;
}

/** What an open start shows until the server says more. */
export const openHold = (marker: ResearchMarker): ResearchHold =>
  marker.unended ? "unended" : "unconfirmed";

/** Neither ever starts research, and both reject when nothing answered. */
type Inquiry =
  /** Read only. */
  | "recheck"
  /** Make sure a start the server has not admitted never runs. */
  | "withdraw";
type Inquire = (
  inquiry: Inquiry, sessionId: string, outlineId: string,
) => Promise<void> | undefined;
const inquirers = new Set<Inquire>();

/** The chat state that owns a conversation answers for it. */
export function onResearchInquiry(inquire: Inquire): () => void {
  inquirers.add(inquire);
  return () => inquirers.delete(inquire);
}

export async function inquireResearch(
  inquiry: Inquiry, sessionId: string, outlineId: string,
): Promise<void> {
  await Promise.all([...inquirers].map((inquire) => inquire(inquiry, sessionId, outlineId)));
}

const NONE: ReadonlySet<string> = new Set();
const withdrawals = new Map<string, ReadonlySet<string>>();

/** Outlines whose last start the server can still withdraw: it answers by id,
 *  and has not admitted that start. */
export const withdrawableResearch = (
  sessionId: string | null | undefined,
): ReadonlySet<string> => (sessionId && withdrawals.get(sessionId)) || NONE;

export function offerWithdrawal(sessionId: string, outlineId: string, offered: boolean): void {
  const current = withdrawableResearch(sessionId);
  if (current.has(outlineId) === offered) return;
  const next = new Set(current);
  if (offered) next.add(outlineId);
  else next.delete(outlineId);
  withdrawals.set(sessionId, next);
  listeners.forEach((listener) => listener());
}

export function resetResearchHolds(): void {
  holds.clear();
  withdrawals.clear();
  listeners.forEach((listener) => listener());
}

// ── Asking the server ───────────────────────────────────────────────────────

/** Neither `unknown` nor `reserved` means it will not start: it can still
 *  arrive. `retired` never can. `turn_deleted` ran, and was deleted since.
 *  `execution_ended` is false while it runs, and also after its worker was
 *  lost: it may still be running, and nothing may be started in its place. */
export interface ResearchReceipt {
  state: "unknown" | "reserved" | "bound" | "retired" | "turn_deleted";
  turn: {
    id: string;
    status: string;
    failure_code: string;
    assistant_message_id: number | string | null;
  } | null;
  execution_ended: boolean | null;
}

/** An admitted run of an outline, from any device that named the outline. */
export type ResearchAttempt = ResearchReceipt & { submission_id: string };

export interface ResearchCapabilities {
  /** Starts can be looked up and withdrawn by id. */
  recovery: boolean;
  /** One run per outline at a time; a new one must name the latest. */
  guard: boolean;
}

const RECEIPT_STATES = new Set<unknown>([
  "unknown", "reserved", "bound", "retired", "turn_deleted",
]);

/** What this server can do. Throws when it cannot be reached: that is not the
 *  same as a server that lacks the feature. */
export function researchCapabilities(workspaceId: string): Promise<ResearchCapabilities> {
  return withClientCache(`research-submission-recovery:${workspaceId}`, async () => {
    const response = await apiFetch(
      apiUrl(scopedUrl("/api/sessions/capabilities", workspaceId)),
    );
    // Servers from before this route have no recovery either.
    if (response.status === 404) return { recovery: false, guard: false };
    if (!response.ok) throw new Error("Session capabilities unavailable");
    const capabilities = (await response.json()) as {
      submission_recovery?: unknown;
      research_outline_guard?: unknown;
    } | null;
    const recovery = capabilities?.submission_recovery === true;
    return { recovery, guard: recovery && capabilities?.research_outline_guard === true };
  });
}

function understood(value: ResearchReceipt | null | undefined): ResearchReceipt {
  if (!value || !RECEIPT_STATES.has(value.state) || (value.state === "bound" && !value.turn?.id)) {
    throw new Error("Research status not understood");
  }
  return value;
}

/** Newest first. Empty does not prove that none ran: requests on their way and
 *  older clients are not listed. */
export async function outlineAttempts(
  sessionId: string,
  outlineId: string,
  workspaceId: string,
): Promise<ResearchAttempt[]> {
  const path =
    `/api/sessions/${encodeURIComponent(sessionId)}/submissions` +
    `?outline_message_id=${encodeURIComponent(outlineId)}`;
  const response = await apiFetch(apiUrl(scopedUrl(path, workspaceId)), { cache: "no-store" });
  if (!response.ok) throw new Error("Research status unavailable");
  const { attempts } = (await response.json()) as { attempts: ResearchAttempt[] };
  attempts.forEach(understood);
  return attempts;
}

async function receipt(
  marker: ResearchMarker,
  workspaceId: string,
  action: "" | "/retire",
): Promise<ResearchReceipt> {
  const path =
    `/api/sessions/${encodeURIComponent(marker.sessionId)}` +
    `/submissions/${encodeURIComponent(marker.submissionId)}${action}`;
  const response = await apiFetch(apiUrl(scopedUrl(path, workspaceId)), {
    method: action ? "POST" : "GET",
    cache: "no-store",
  });
  // A 404 is a trashed conversation or another workspace, not an answer.
  if (!response.ok) throw new Error("Research status unavailable");
  return understood((await response.json()) as ResearchReceipt | null);
}

/** Read only. */
export const researchReceipt = (marker: ResearchMarker, workspaceId: string) =>
  receipt(marker, workspaceId, "");

/** Make sure it can never start, or learn which turn it already has. That turn
 *  is left alone. */
export const retireResearch = (marker: ResearchMarker, workspaceId: string) =>
  receipt(marker, workspaceId, "/retire");
