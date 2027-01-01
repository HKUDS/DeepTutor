import test from "node:test";
import assert from "node:assert/strict";

import {
  sliceAtCodePointBoundaries,
  truncateAtCodePointBoundary,
} from "../lib/text-codepoints";

const EMOJI = "😀";

test("truncation never leaves an unpaired high surrogate", () => {
  assert.equal(truncateAtCodePointBoundary("a" + EMOJI, 2), "a");
  assert.equal(truncateAtCodePointBoundary("a" + EMOJI, 3), "a" + EMOJI);
});

test("slicing moves both edges off a split surrogate pair", () => {
  const text = "a" + EMOJI + "b";
  // from is the low half; to is the high half.
  assert.equal(sliceAtCodePointBoundaries(text, 2, 3), "");
  assert.equal(sliceAtCodePointBoundaries(text, 1, 3), EMOJI);
  assert.equal(sliceAtCodePointBoundaries(text, 0, 2), "a");
});

test("ordinary slices keep their exact UTF-16 indices", () => {
  assert.equal(sliceAtCodePointBoundaries("abcdef", 1, 4), "bcd");
  assert.equal(sliceAtCodePointBoundaries("abcdef", -2, 99), "abcdef");
  assert.equal(sliceAtCodePointBoundaries("abcdef", 3, 1), "");
});
