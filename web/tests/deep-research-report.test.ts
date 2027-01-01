import test from "node:test";
import assert from "node:assert/strict";
import type { StreamEvent } from "../features/chat/model/protocol";
import {
  authoritativeResearchReport,
  heldOutlineStatus,
  isConfirmedResearchFollowup,
  normalizeDeepResearchReportFormatting,
  researchFollowupStatus,
  researchRunsAfter,
  shouldReturnToChatAfterResearch,
} from "../lib/deep-research-report";

function event(
  type: StreamEvent["type"],
  options: Partial<StreamEvent> = {},
): StreamEvent {
  return { type, source: "deep_research", ...options } as StreamEvent;
}

test("repairs a legacy report title joined directly to its first section", () => {
  assert.equal(
    normalizeDeepResearchReportFormatting("# 报告标题## 1. 引言\n\n正文。"),
    "# 报告标题\n\n## 1. 引言\n\n正文。",
  );
  assert.equal(
    normalizeDeepResearchReportFormatting("# 报告标题\n\n## 1. 引言"),
    "# 报告标题\n\n## 1. 引言",
  );
});

test("only a confirmed research run may merge with an outline preview", () => {
  const reportEvents = [
    event("stage_start", { stage: "researching" }),
    event("result", { metadata: { response: "# Full report" } }),
  ];
  const regeneratedOutline = [
    event("stage_start", { stage: "decomposing" }),
    event("result", { metadata: { outline_preview: true } }),
  ];

  assert.equal(isConfirmedResearchFollowup(reportEvents), true);
  assert.equal(isConfirmedResearchFollowup(regeneratedOutline), false);
});

test("the normalized result response wins over malformed streamed content", () => {
  const events = [
    event("result", {
      metadata: { response: "# Report\n\n## 1. Introduction\n\nComplete." },
    }),
  ];
  assert.equal(
    authoritativeResearchReport(events, "# Report## 1. Introduction"),
    "# Report\n\n## 1. Introduction\n\nComplete.",
  );
});

test("a terminal confirmed research run returns the composer to chat", () => {
  const events = [
    event("stage_start", { stage: "reporting", turn_id: "turn_report" }),
    event("done", {
      turn_id: "turn_report",
      metadata: { status: "completed" },
    }),
  ];
  assert.equal(shouldReturnToChatAfterResearch(events), true);
  assert.equal(
    shouldReturnToChatAfterResearch([
      event("result", { metadata: { outline_preview: true } }),
      event("done", { metadata: { status: "completed" } }),
    ]),
    false,
  );
});

test("a completed turn with a structurally truncated report is shown as failed", () => {
  const incomplete = [
    event("stage_start", { stage: "reporting" }),
    event("result", {
      metadata: { response: "# Report\n\n## 1. Introduction\n\nThis cuts off" },
    }),
    event("done", { metadata: { status: "completed" } }),
  ];
  const complete = [
    event("stage_start", { stage: "reporting" }),
    event("result", {
      metadata: {
        response:
          "# Report\n\n## 1. Introduction\n\nIntro.\n\n## 2. Findings\n\nEvidence.\n\n## 3. Conclusion\n\nDone.",
      },
    }),
    event("done", { metadata: { status: "completed" } }),
  ];

  assert.equal(researchFollowupStatus(incomplete), "failed");
  assert.equal(researchFollowupStatus(complete), "done");
});

const outlineRow = {
  role: "assistant",
  capability: "deep_research",
  events: [event("result", { metadata: { outline_preview: true } })],
};
const ask = { role: "user" };
const run = (...events: StreamEvent[]) => ({
  role: "assistant",
  capability: "deep_research",
  events,
});
const refused = (metadata = {}) =>
  run(event("error", { metadata: { turn_terminal: true, ...metadata } }));
const report = (status: string) =>
  run(
    event("stage_start", { stage: "researching" }),
    event("done", { metadata: { status } }),
  );

test("a refused start fails the outline, however often", () => {
  assert.deepEqual(researchRunsAfter([ask, outlineRow, refused()], 1), {
    status: "failed", report: null, superseded: [], runs: 1, live: false,
  });
  assert.deepEqual(researchRunsAfter([ask, outlineRow, refused(), refused()], 1), {
    status: "failed", report: null, superseded: [2], runs: 2, live: false,
  });
});

test("a retry reports into the outline past the refusal before it", () => {
  // Between the two the outline is neither failed nor started.
  assert.equal(researchRunsAfter([ask, outlineRow, refused(), run()], 1).status, "editing");
  const rows = [ask, outlineRow, refused(), run(event("stage_start", { stage: "researching" }))];
  assert.deepEqual(researchRunsAfter(rows, 1), {
    status: "researching", report: 3, superseded: [2], runs: 2, live: false,
  });
});

test("retrying research that broke off does not unlock on the old failure", () => {
  const rows = [ask, outlineRow, report("failed")];
  assert.equal(researchRunsAfter(rows, 1).status, "failed");
  // Its partial report stays until the new run has one.
  assert.deepEqual(researchRunsAfter([...rows, run()], 1), {
    status: "editing", report: 2, superseded: [], runs: 2, live: true,
  });
});

test("research that ended without a closing frame is failed, not running", () => {
  const research = event("stage_start", { stage: "researching" });
  const ended = event("error", { metadata: { turn_terminal: true } });
  const passing = event("error", { metadata: {} });
  assert.equal(researchRunsAfter([ask, outlineRow, run(research, ended)], 1).status, "failed");
  assert.equal(researchRunsAfter([ask, outlineRow, run(research, passing)], 1).status, "researching");
});

test("a dropped start is unconfirmed, not failed", () => {
  const rows = [ask, outlineRow, refused({ unconfirmed: true })];
  assert.equal(researchRunsAfter(rows, 1).status, "unconfirmed");
  // Started again by hand, the first may still be running: keep saying so.
  assert.deepEqual(researchRunsAfter([...rows, run()], 1), {
    status: "editing", report: null, superseded: [], runs: 2, live: true,
  });
});

test("a failure asked for in the composer is not the outline's", () => {
  assert.equal(researchRunsAfter([ask, outlineRow, ask, refused()], 1).status, "editing");
  // Starting the outline after some chat still is.
  const chat = { role: "assistant", capability: "chat", events: [] };
  assert.equal(researchRunsAfter([ask, outlineRow, ask, chat, refused()], 1).status, "failed");
});

test("one outline's doubt does not reach another", () => {
  const rows = [ask, outlineRow, refused({ unconfirmed: true }), ask, outlineRow, refused()];
  assert.equal(researchRunsAfter(rows, 1).status, "unconfirmed");
  assert.equal(researchRunsAfter(rows, 4).status, "failed");
});

test("a hold speaks only where the transcript cannot", () => {
  const at = (rows: Parameters<typeof researchRunsAfter>[0], hold: "unconfirmed" | "failed") =>
    heldOutlineStatus(researchRunsAfter(rows, 1), hold);
  assert.equal(at([ask, outlineRow], "unconfirmed"), "unconfirmed");
  // Settled as never started: the dropped row no longer decides.
  assert.equal(at([ask, outlineRow, refused({ unconfirmed: true })], "failed"), "failed");
  assert.equal(at([ask, outlineRow, refused()], "unconfirmed"), "unconfirmed");
  // A run on screen is the better witness, from its first empty row on.
  assert.equal(at([ask, outlineRow, run()], "failed"), "editing");
  const started = run(event("stage_start", { stage: "researching" }));
  assert.equal(at([ask, outlineRow, started], "failed"), "researching");
  assert.equal(heldOutlineStatus({ status: "done", live: false }, "unconfirmed"), "done");
  // A lost worker's last frame still reads as running; the server knows better.
  assert.equal(heldOutlineStatus({ status: "researching", live: false }, "unended"), "unended");
});

test("a later outline keeps its own runs", () => {
  const rows = [ask, outlineRow, ask, outlineRow, refused()];
  assert.equal(researchRunsAfter(rows, 1).status, "editing");
  assert.equal(researchRunsAfter(rows, 3).status, "failed");
});
