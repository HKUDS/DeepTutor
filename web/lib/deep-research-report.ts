import type { StreamEvent } from "@/features/chat/model/protocol";

export type DeepResearchFollowupStatus = "researching" | "done" | "failed";
export type DeepResearchOutlineStatus =
  | "editing"
  | "unconfirmed"
  | "unended"
  | DeepResearchFollowupStatus;

function eventMetadata(event: StreamEvent): Record<string, unknown> {
  return (event.metadata ?? {}) as Record<string, unknown>;
}

type ResearchRow = {
  role: string;
  capability?: string | null;
  events?: StreamEvent[];
};

const isResearchReply = (row: ResearchRow) =>
  row.role === "assistant" && row.capability === "deep_research";

export function hasOutlinePreview(events: StreamEvent[] | undefined): boolean {
  return Boolean(
    events?.some(
      (event) =>
        event.type === "result" &&
        eventMetadata(event).outline_preview === true,
    ),
  );
}

/** Whether a row is a run that "Start Research" began. That request shows no
 *  message of its own, so unlike any other reply it follows no user row. */
export function isResearchRun(rows: ResearchRow[], index: number): boolean {
  const row = rows[index];
  if (!row || !isResearchReply(row) || hasOutlinePreview(row.events)) {
    return false;
  }
  for (let before = index - 1; before >= 0; before -= 1) {
    if (rows[before].role !== "system") return rows[before].role !== "user";
  }
  return false;
}

const endOf = (row: ResearchRow | undefined) =>
  row?.events?.find(
    (event) =>
      event.type === "error" && Boolean(eventMetadata(event).turn_terminal),
  );

/** Sent, and the connection dropped before any answer: it may be running. */
const unanswered = (row: ResearchRow | undefined) => {
  const ended = endOf(row);
  return Boolean(ended && eventMetadata(ended).unconfirmed);
};

/** What the outline shows. A hold is what the server said, or could not say,
 *  about a start the transcript does not show; a running or finished run in
 *  the transcript is the better witness. */
export function heldOutlineStatus(
  { status, live }: { status: DeepResearchOutlineStatus; live: boolean },
  hold: Exclude<DeepResearchOutlineStatus, "editing" | "done"> | undefined,
): DeepResearchOutlineStatus {
  // A lost worker leaves its last frame behind, which still reads as running.
  if (hold === "unended" && status === "researching") return hold;
  return !hold || live || status === "researching" || status === "done"
    ? status
    : hold;
}

/**
 * What came of the outline at `index`, up to the next outline.
 *
 * `status` is the latest run's: an earlier failure must not unlock the outline
 * while a retry is starting. `report` is the latest run that got as far as
 * researching. `superseded` are runs refused before that and tried again; one
 * never answered is not among them, as it may still be running.
 */
export function researchRunsAfter(
  rows: ResearchRow[],
  index: number,
): {
  status: DeepResearchOutlineStatus;
  report: number | null;
  superseded: number[];
  /** How many runs there were, and whether the last has said nothing yet. */
  runs: number;
  live: boolean;
} {
  const runs: Array<{ index: number; started: boolean }> = [];
  for (let next = index + 1; next < rows.length; next += 1) {
    if (!isResearchReply(rows[next])) continue;
    if (hasOutlinePreview(rows[next].events)) break;
    const started = isConfirmedResearchFollowup(rows[next].events);
    if (started || isResearchRun(rows, next)) runs.push({ index: next, started });
  }
  const latest = runs.at(-1);
  const latestRow = latest && rows[latest.index];
  let status: DeepResearchOutlineStatus = "editing";
  if (latest?.started) {
    status = researchFollowupStatus(latestRow?.events);
    // The turn ended without its closing frame.
    if (status === "researching" && endOf(latestRow) && !unanswered(latestRow))
      status = "failed";
  }
  // Sent, and never answered: it may be running, so it has not failed.
  else if (unanswered(latestRow)) status = "unconfirmed";
  else if (endOf(latestRow)) status = "failed";
  return {
    status,
    report: runs.findLast((run) => run.started)?.index ?? null,
    superseded: runs
      .filter(
        (run) =>
          !run.started && run !== latest && !unanswered(rows[run.index]),
      )
      .map((run) => run.index),
    runs: runs.length,
    live: latest !== undefined && status === "editing",
  };
}

export function isConfirmedResearchFollowup(
  events: StreamEvent[] | undefined,
): boolean {
  if (!events?.length) return false;
  if (hasOutlinePreview(events)) return false;
  return events.some(
    (event) => event.stage === "researching" || event.stage === "reporting",
  );
}

export function researchFollowupStatus(
  events: StreamEvent[] | undefined,
): DeepResearchFollowupStatus {
  const done = [...(events ?? [])]
    .reverse()
    .find((event) => event.type === "done");
  if (!done) return "researching";
  const status = String(eventMetadata(done).status || "completed");
  if (status !== "completed") return "failed";
  const response = authoritativeResearchReport(events, "");
  return isStructurallyCompleteResearchReport(response) ? "done" : "failed";
}

function isStructurallyCompleteResearchReport(content: string): boolean {
  const normalized = normalizeDeepResearchReportFormatting(content).trim();
  if (!normalized) return false;
  // A confirmed outline always has at least one researched section, so a
  // complete report needs introduction + one body section + conclusion.
  const numberedSections = normalized.match(/^##\s+\d+\.\s*\S/gm) ?? [];
  if (numberedSections.length < 3) return false;
  if (normalized.endsWith("</details>")) return true;
  return /[.!?。！？)\]）】]$/.test(normalized);
}

export function normalizeDeepResearchReportFormatting(content: string): string {
  if (!content) return content;
  return content.replace(/^(# [^\r\n]*?)(?=##\s+\d+\.\s*)/, "$1\n\n");
}

export function authoritativeResearchReport(
  events: StreamEvent[] | undefined,
  fallback: string,
): string {
  for (let index = (events?.length ?? 0) - 1; index >= 0; index -= 1) {
    const event = events?.[index];
    if (!event || event.type !== "result") continue;
    const metadata = eventMetadata(event);
    if (metadata.outline_preview === true) continue;
    const response = metadata.response;
    if (typeof response === "string" && response.trim()) {
      return normalizeDeepResearchReportFormatting(response);
    }
  }
  return normalizeDeepResearchReportFormatting(fallback);
}

export function shouldReturnToChatAfterResearch(
  events: StreamEvent[] | undefined,
): boolean {
  if (!isConfirmedResearchFollowup(events)) return false;
  return Boolean(events?.some((event) => event.type === "done"));
}
