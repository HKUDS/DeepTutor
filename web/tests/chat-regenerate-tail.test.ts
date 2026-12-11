import test from "node:test";
import assert from "node:assert/strict";

import { canRegenerateVisibleTail } from "../lib/chat-resend";

type Msg = {
  id: number;
  role: "user" | "assistant";
  parentMessageId?: number | null;
  failedSubmission?: boolean;
};

test("regenerate is allowed only on the visible completed tail", () => {
  const messages: Msg[] = [
    { id: 1, role: "user", parentMessageId: null },
    { id: 2, role: "assistant", parentMessageId: 1 },
  ];
  assert.equal(canRegenerateVisibleTail(messages, {}), true);
});

test("regenerate refuses an unsent user tail", () => {
  const messages: Msg[] = [
    { id: 1, role: "user", parentMessageId: null },
    { id: 2, role: "assistant", parentMessageId: 1 },
    { id: 3, role: "user", parentMessageId: 2, failedSubmission: true },
  ];
  assert.equal(canRegenerateVisibleTail(messages, {}), false);
});

test("regenerate refuses when the flat tail is on a hidden branch", () => {
  const messages: Msg[] = [
    { id: 1, role: "user", parentMessageId: null },
    { id: 2, role: "assistant", parentMessageId: 1 },
    { id: 3, role: "user", parentMessageId: 2 },
    { id: 4, role: "assistant", parentMessageId: 3 },
    { id: 5, role: "user", parentMessageId: 2 },
    { id: 6, role: "assistant", parentMessageId: 5 },
  ];
  assert.equal(canRegenerateVisibleTail(messages, { "2": 3 }), false);
});

test("regenerate allows an orphaned failed turn with a saved user row", () => {
  const messages: Msg[] = [
    { id: 1, role: "user", parentMessageId: null },
    {
      id: 2,
      role: "user",
      parentMessageId: 1,
      orphanedFailedTurn: { retryable: true },
    },
  ] as Msg[];
  assert.equal(canRegenerateVisibleTail(messages, { "1": 2 }), true);
});

test("regenerate refuses when the visible tail has no reply yet", () => {
  const messages: Msg[] = [
    { id: 1, role: "user", parentMessageId: null },
    { id: 2, role: "user", parentMessageId: 1 },
  ];
  assert.equal(canRegenerateVisibleTail(messages, { "1": 2 }), false);
});
