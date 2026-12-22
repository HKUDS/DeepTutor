import test from "node:test";
import assert from "node:assert/strict";

import { countPhraseOccurrences } from "../lib/reading-find";

test("matches a complete phrase rather than its individual words", () => {
  assert.equal(
    countPhraseOccurrences(
      "rank of a matrix; rank and matrix; a matrix of rank",
      "rank of a matrix",
    ),
    1,
  );
});

test("counts repeated matches on the same page", () => {
  assert.equal(
    countPhraseOccurrences(
      "rank of a matrix, then rank of a matrix again",
      "rank of a matrix",
    ),
    2,
  );
});

test("matches without case sensitivity and ignores surrounding whitespace", () => {
  assert.equal(countPhraseOccurrences("RANK OF A MATRIX", "  rank of a matrix "), 1);
});

test("returns zero for an empty phrase or no match", () => {
  assert.equal(countPhraseOccurrences("rank of a matrix", "   "), 0);
  assert.equal(countPhraseOccurrences("rank and matrix", "rank of a matrix"), 0);
});
