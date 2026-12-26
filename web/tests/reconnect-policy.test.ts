import test from "node:test";
import assert from "node:assert/strict";

import { shouldReconnect } from "../features/chat/transport/reconnect-policy";

test("an active turn reconnects through transient drops", () => {
  assert.equal(
    shouldReconnect({ attempt: 6, activeTurnId: "turn-1", pageVisible: true }),
    true,
  );
});

test("an active turn stops after a bounded streak of failed handshakes", () => {
  assert.equal(
    shouldReconnect({ attempt: 7, activeTurnId: "turn-1", pageVisible: true }),
    false,
  );
});

test("an idle hidden tab does not reconnect", () => {
  assert.equal(
    shouldReconnect({ attempt: 0, activeTurnId: null, pageVisible: false }),
    false,
  );
});
