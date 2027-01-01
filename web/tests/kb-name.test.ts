import test from "node:test";
import assert from "node:assert/strict";

import {
  KB_NAME_MAX_LENGTH,
  forbiddenKbNameChars,
  isValidKbName,
  normalizeKbName,
} from "../lib/kb-name";

test("reserved path and URL characters are reported", () => {
  assert.deepEqual(forbiddenKbNameChars("a/b?c#d"), ["#", "/", "?"]);
  assert.equal(isValidKbName("course/notes"), false);
});

test("control characters are rejected like the backend does", () => {
  assert.equal(isValidKbName("line\nbreak"), false);
  assert.equal(isValidKbName("tab\tname"), false);
  assert.equal(isValidKbName("nul\0name"), false);
  assert.equal(isValidKbName("regular name"), true);
});

test("the length limit counts Unicode code points, not UTF-16 units", () => {
  assert.equal(KB_NAME_MAX_LENGTH, 120);
  assert.equal(isValidKbName("😀".repeat(KB_NAME_MAX_LENGTH)), true);
  assert.equal(isValidKbName("😀".repeat(KB_NAME_MAX_LENGTH + 1)), false);
  assert.equal(isValidKbName("a".repeat(KB_NAME_MAX_LENGTH)), true);
  assert.equal(isValidKbName("a".repeat(KB_NAME_MAX_LENGTH + 1)), false);
});

test("the name is NFC-normalized before measuring and validating", () => {
  // 120 decomposed `e + combining acute` characters are 240 UTF-16 units but
  // normalize to 120 code points, which is exactly what the backend accepts.
  assert.equal(isValidKbName("e\u0301".repeat(KB_NAME_MAX_LENGTH)), true);
  assert.equal(
    isValidKbName("e\u0301".repeat(KB_NAME_MAX_LENGTH + 1)),
    false,
  );
});

test("empty and dot-only names stay invalid", () => {
  for (const name of ["", "   ", ".", "..", " . "]) {
    assert.equal(isValidKbName(name), false, JSON.stringify(name));
  }
});

test("uses Python whitespace semantics when normalizing the submitted name", () => {
  assert.equal(isValidKbName("\u0085"), false);
  assert.equal(normalizeKbName("\u001c\u0085e\u0301\u001f"), "é");
  assert.equal(normalizeKbName("\ufeffname"), "\ufeffname");
  assert.equal(isValidKbName("x\u001cy"), false);
});
