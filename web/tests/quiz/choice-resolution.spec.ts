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
});
