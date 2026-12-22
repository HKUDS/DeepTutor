import { describe, expect, it } from "vitest";

import { countPhraseOccurrences } from "@/lib/reading-find";

describe("countPhraseOccurrences", () => {
  it("matches a complete phrase rather than its individual words", () => {
    expect(
      countPhraseOccurrences(
        "rank of a matrix; rank and matrix; a matrix of rank",
        "rank of a matrix",
      ),
    ).toBe(1);
  });

  it("counts repeated matches on the same page", () => {
    expect(
      countPhraseOccurrences(
        "rank of a matrix, then rank of a matrix again",
        "rank of a matrix",
      ),
    ).toBe(2);
  });

  it("matches without case sensitivity and ignores surrounding whitespace", () => {
    expect(countPhraseOccurrences("RANK OF A MATRIX", "  rank of a matrix ")).toBe(1);
  });

  it("returns zero for an empty phrase or no match", () => {
    expect(countPhraseOccurrences("rank of a matrix", "   ")).toBe(0);
    expect(countPhraseOccurrences("rank and matrix", "rank of a matrix")).toBe(0);
  });
});
