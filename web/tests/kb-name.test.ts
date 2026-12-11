import test from "node:test";
import assert from "node:assert/strict";

import {
  forbiddenKbNameChars,
  isValidKbName,
} from "../lib/kb-name";

test("reserved path and URL separators stay rejected", () => {
  assert.deepEqual(forbiddenKbNameChars("a/b?c#d"), ["#", "/", "?"]);
  assert.equal(isValidKbName("a/b"), false);
  assert.equal(isValidKbName("notes"), true);
});

test("control characters are rejected like the backend", () => {
  assert.equal(isValidKbName("a\nb"), false);
  assert.equal(isValidKbName("a\tb"), false);
  assert.equal(isValidKbName("a\u007fb"), false);
});

test("the length limit counts code points, not UTF-16 units", () => {
  assert.equal(isValidKbName("😀".repeat(100)), true);
  assert.equal(isValidKbName("😀".repeat(120)), true);
  assert.equal(isValidKbName("😀".repeat(121)), false);
  assert.equal(isValidKbName("a".repeat(120)), true);
  assert.equal(isValidKbName("a".repeat(121)), false);
});

test("names are normalized to NFC before validation", () => {
  // Decomposed e + combining acute is one code point after NFC, so a 120
  // code-point boundary does not turn into 121.
  assert.equal(isValidKbName("e\u0301"), true);
  assert.equal(isValidKbName("e\u0301".repeat(120)), true);
});

test("empty and dot-only names stay rejected", () => {
  assert.equal(isValidKbName(""), false);
  assert.equal(isValidKbName("   "), false);
  assert.equal(isValidKbName("."), false);
  assert.equal(isValidKbName(".."), false);
});
