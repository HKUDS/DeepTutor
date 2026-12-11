import { describe, expect, it } from "vitest";
import { resolveChoiceAnswerKey } from "@/lib/quiz-question-type";

describe("choice answer resolution", () => {
  const options = { A: "Berlin", B: "Paris", C: "Madrid" };
  it.each(["B", " paris ", "B)", "B.", "(B)", "B:", "B -", "B) Paris", "b. PARIS", "(B) Paris", "B: Paris", "B - Paris"])("resolves %s", (answer) => {
    expect(resolveChoiceAnswerKey(answer, options)).toBe("B");
  });
  it.each(["Capital of France", "B) Madrid", "B - Berlin", "D", "", "constructor"])("rejects %s", (answer) => {
    expect(resolveChoiceAnswerKey(answer, options)).toBe("");
  });
  it.each(["B", "B) Paris", "Paris"])("resolves %s with lowercase option keys", (answer) => {
    expect(resolveChoiceAnswerKey(answer, { a: "Berlin", b: "Paris" })).toBe("B");
  });
  it("rejects an explicit label that also names a different option's text", () => {
    expect(resolveChoiceAnswerKey("B) Madrid", { A: "B) Madrid", B: "Paris", C: "Madrid" })).toBe("");
  });
});
