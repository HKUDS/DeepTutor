import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  decideIdleTurnRecovery,
  resolveLoadedRunStatus,
} from "../lib/chat-idle-recovery";

test("an idle live turn is resumed instead of being marked failed", () => {
  assert.deepEqual(
    decideIdleTurnRecovery({
      isStreaming: true,
      hasPendingUserInput: false,
      activeTurnId: "turn_research",
      lastSeq: 42,
      updatedAt: 1_000,
      now: 181_001,
      idleTimeoutMs: 180_000,
    }),
    {
      kind: "resubscribe",
      message: {
        type: "resume_from",
        turn_id: "turn_research",
        seq: 42,
        protocol_version: "2.0",
      },
    },
  );
});

test("a paused ask-user turn is not touched by the idle watchdog", () => {
  assert.deepEqual(
    decideIdleTurnRecovery({
      isStreaming: true,
      hasPendingUserInput: true,
      activeTurnId: "turn_waiting",
      lastSeq: 7,
      updatedAt: 1_000,
      now: 999_999,
      idleTimeoutMs: 180_000,
    }),
    { kind: "none" },
  );
});

test("a stale stream without a server turn id requests reconciliation", () => {
  const decision = decideIdleTurnRecovery({
    isStreaming: true,
    hasPendingUserInput: false,
    activeTurnId: null,
    lastSeq: 0,
    updatedAt: 1_000,
    now: 181_001,
    idleTimeoutMs: 180_000,
  });

  assert.equal(decision.kind, "reconcile");
});

/* ── Opening a conversation the backend never closed out ────────────────
   The backend marks a session `running` when a turn starts and clears it at
   the end, so a process that dies mid-turn leaves the row saying `running`
   forever. Believing it put the surface into "answering" with nothing to
   answer: Stop instead of Send, and no way back but a new conversation. */

const MINUTE = 60_000;
const NOW = Date.UTC(2026, 8, 2, 12, 0, 0);

test("a running turn touched moments ago is still running", () => {
  const now = NOW;
  assert.equal(
    resolveLoadedRunStatus("running", now - 5_000, now, 180_000),
    "running",
  );
});

test("a running row older than the idle window is not a live turn", () => {
  const now = NOW;
  assert.equal(
    resolveLoadedRunStatus("running", now - 4 * 24 * 60 * MINUTE, now, 180_000),
    "idle",
  );
});

test("only running is ever second-guessed", () => {
  const now = NOW;
  const ancient = now - 4 * 24 * 60 * MINUTE;
  for (const status of ["idle", "completed", "failed", "cancelled"] as const) {
    assert.equal(resolveLoadedRunStatus(status, ancient, now, 180_000), status);
  }
});

test("a missing timestamp leaves the server's word alone", () => {
  const now = NOW;
  assert.equal(resolveLoadedRunStatus("running", 0, now, 180_000), "running");
  assert.equal(
    resolveLoadedRunStatus("running", Number.NaN, now, 180_000),
    "running",
  );
});

test("the loader vets the stored status and skips subscribing to a stale turn", () => {
  const adapter = readFileSync("features/chat/ChatStateAdapter.tsx", "utf8");

  // The verdict has to reach both the state and the subscribe: opening a
  // socket for a turn we just judged dead would wait for events that can
  // never arrive. The dispatched status starts from the verdict (it is
  // only overridden when an unsent submission is restored, #1594).
  assert.match(adapter, /const loadedStatus = resolveLoadedRunStatus\(/);
  assert.match(adapter, /let restoredStatus = loadedStatus;/);
  assert.match(adapter, /status: restoredStatus,/);
  assert.match(
    adapter,
    /const activeTurnId = activeTurn\?\.turn_id \|\| activeTurn\?\.id \|\| "";/,
  );
  assert.match(adapter, /if \(activeTurnId && loadedStatus === "running"\)/);
  // The parked (waiting_input) resubscribe is gated the same way: only an
  // actively parked turn opens a socket for its stream.
  assert.match(
    adapter,
    /else if \(activeTurnId && String\(session\.status \|\| ""\) === "waiting_input"\)/,
  );

  // And a row with nothing in it is not a message. One such row used to be
  // enough to hide a surface's empty state while rendering an empty bubble.
  assert.match(adapter, /\(message\.attachments\?\.length \?\? 0\) > 0/);
});

/* ── The watchdog's third verdict ─────────────────────────────────────────
   `decideIdleTurnRecovery` has always been able to answer `reconcile`: the
   idle window elapsed, no turn id ever reached this tab, so there is nothing
   to re-subscribe to. Nothing handled it. The session kept saying `running`
   indefinitely — the composer offered Stop with nothing to stop, and a
   learning block kept its generating skeleton — while every turn on the
   server had already finished. */

test("the watchdog reconciles a turn whose id never arrived", () => {
  const adapter = readFileSync("features/chat/ChatStateAdapter.tsx", "utf8");

  // The reconcile verdict has to reach the server. A bare timestamp touch
  // keeps the marker alive and is what left sessions running forever.
  assert.match(adapter, /decision\.kind === "reconcile"/);
  assert.match(adapter, /void loadSession\(key, \{ revalidate: true \}\)/);
  // Drafts exist only in this tab; asking the server for one would 404.
  assert.match(adapter, /if \(!key\.startsWith\("draft_"\)\)/);
  // The reconcile runs inside the interval, so a rejection must not escape it.
  assert.match(adapter, /Failed to reconcile an idle turn/);
});
