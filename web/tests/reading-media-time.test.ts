import test from "node:test";
import assert from "node:assert/strict";

import { formatMediaTime } from "../lib/reading-media-time";

test("a non-finite duration renders as zero, never NaN", () => {
  assert.equal(formatMediaTime(Infinity), "0:00");
  assert.equal(formatMediaTime(-Infinity), "0:00");
  assert.equal(formatMediaTime(Number.NaN), "0:00");
});

test("normal durations keep their minute boundary", () => {
  assert.equal(formatMediaTime(72), "1:12");
  assert.equal(formatMediaTime(3723), "1:02:03");
});
