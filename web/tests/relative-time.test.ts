import test from "node:test";
import assert from "node:assert/strict";

import { formatRelativeTime } from "../lib/relative-time";

test("rounding never overflows the unit threshold", () => {
  const now = 1_800_000_000_000;
  const original = Date.now;
  Date.now = () => now;
  try {
    for (const seconds of [3599, 86399, 604799]) {
      const output = formatRelativeTime(now / 1000 - seconds, "en");
      assert.doesNotMatch(output, /^(60 minutes|24 hours|7 days) ago$/);
    }
  } finally {
    Date.now = original;
  }
});

test("a malformed locale falls back instead of throwing", () => {
  assert.doesNotThrow(() => formatRelativeTime(Date.now() / 1000 - 30, "en_US"));
  assert.equal(typeof formatRelativeTime(Date.now() / 1000 - 30, "!"), "string");
});
