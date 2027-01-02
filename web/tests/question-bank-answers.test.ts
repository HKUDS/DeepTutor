import assert from "node:assert/strict";
import test from "node:test";
import { questionBankAnswerKeys } from "../lib/question-bank-answers";

test("an option label wins over an identical body in any option order", () => {
  for (const options of [{ A: "H", B: "C", C: "O" }, { C: "O", B: "C", A: "H" }]) {
    assert.deepEqual(questionBankAnswerKeys(" c ", options, "infer"), ["C"]);
    assert.deepEqual(questionBankAnswerKeys("C", options, "single"), ["C"]);
    assert.deepEqual(questionBankAnswerKeys("B", options, "single"), ["B"]);
  }
});

test("choice matching accepts stored option text and full label-text answers", () => {
  const options = { A: "Atlantic  ocean", B: "Shade pavement", C: "O" };
  assert.deepEqual(questionBankAnswerKeys("  atlantic ocean ", options, "single"), ["A"]);
  assert.deepEqual(questionBankAnswerKeys("O", options, "infer"), ["C"]);
  assert.deepEqual(questionBankAnswerKeys(" C. O ", options, "infer"), ["C"]);
  assert.deepEqual(questionBankAnswerKeys("b)  Shade pavement", options, "single"), ["B"]);
  assert.deepEqual(questionBankAnswerKeys("B: Shade pavement", options, "explicit-multiple"), ["B"]);
  assert.deepEqual(questionBankAnswerKeys("(B) Shade pavement", options, "explicit-multiple"), ["B"]);
  assert.deepEqual(questionBankAnswerKeys("B: Atlantic ocean", options, "explicit-multiple"), []);
});

test("ambiguous legacy text requires a label to identify the choice", () => {
  const options = { A: "Same  answer", B: "same answer", C: "Other" };
  for (const mode of ["single", "multiple", "infer"] as const) {
    assert.deepEqual(questionBankAnswerKeys("Same answer", options, mode), []);
    assert.deepEqual(questionBankAnswerKeys("B. Same answer", options, mode), ["B"]);
  }
  assert.deepEqual(questionBankAnswerKeys("AC", { A: "AC", B: "ac", C: "Other" }, "infer"), []);
});

test("explicit and inferred multi-select recognize compact and delimited keys", () => {
  const options = { A: "H", B: "C", C: "O" };
  assert.deepEqual(questionBankAnswerKeys("AC", options, "infer"), ["A", "C"]);
  assert.deepEqual(questionBankAnswerKeys("A,B", options, "explicit-multiple"), ["A", "B"]);
  assert.deepEqual(questionBankAnswerKeys("A C", options, "multiple"), ["A", "C"]);
  assert.deepEqual(questionBankAnswerKeys("A、C", options, "explicit-multiple"), ["A", "C"]);
  assert.deepEqual(questionBankAnswerKeys("C、 A", options, "infer"), ["C", "A"]);
  assert.deepEqual(questionBankAnswerKeys("AC", options, "single"), []);
  assert.deepEqual(questionBankAnswerKeys("A,X", options, "multiple"), []);
});

test("only explicit multi-select prioritizes label sequences over matching option text", () => {
  for (const answer of ["A B", "AB", "A,B", "A；B", "A、B"]) {
    const options = { A: "Alpha", B: "Beta", C: answer };
    assert.deepEqual(questionBankAnswerKeys(answer, options, "explicit-multiple"), ["A", "B"]);
    for (const mode of ["single", "multiple", "infer"] as const) {
      assert.deepEqual(questionBankAnswerKeys(answer, options, mode), ["C"]);
    }
  }
});

test("repeated labels fall back to a unique literal option body", () => {
  for (const answer of ["A,A", "A、A", "AA", "A,C,A"]) {
    const options = { A: "Alpha", B: answer, C: "Gamma" };
    assert.deepEqual(questionBankAnswerKeys(answer, options, "explicit-multiple"), ["B"]);
    assert.deepEqual(questionBankAnswerKeys(answer, { ...options, B: "Beta" }, "explicit-multiple"), []);
  }
});

test("explicit multi-select falls back to a complete legacy option body", () => {
  const options = { A: "Alpha", B: "A, X", C: "A, quiet  desert" };
  assert.deepEqual(questionBankAnswerKeys("A, X", options, "explicit-multiple"), ["B"]);
  assert.deepEqual(questionBankAnswerKeys("A, quiet desert", options, "explicit-multiple"), ["C"]);
});

test("comma-separated multi-select submissions prioritize unambiguous labels over literal bodies", () => {
  const options = { A: "Alpha", B: "A,A", C: "Gamma" };
  const submitted = { submitted: true };
  assert.deepEqual(questionBankAnswerKeys("A, a", options, "explicit-multiple", submitted), ["A"]);
  assert.deepEqual(questionBankAnswerKeys("A,A", options, "single", submitted), ["B"]);
  assert.deepEqual(questionBankAnswerKeys("A,A", options, "explicit-multiple"), ["B"]);

  const inferred = { ...options, B: "A,C" };
  assert.deepEqual(questionBankAnswerKeys("A、C", inferred, "infer"), ["A", "C"]);
  assert.deepEqual(questionBankAnswerKeys("A,C", inferred, "multiple", submitted), ["A", "C"]);
  assert.deepEqual(questionBankAnswerKeys("A,C", inferred, "infer"), ["B"]);

  const ambiguous = { ...inferred, a: "Another alpha" };
  assert.deepEqual(questionBankAnswerKeys("A,C", ambiguous, "multiple", submitted), ["B"]);
});

test("missing, blank and unmatched answers leave options unmarked", () => {
  const options = { A: "H", B: "", C: "O" };
  for (const answer of [null, undefined, "", "   ", "X"]) {
    assert.deepEqual(questionBankAnswerKeys(answer, options, "infer"), []);
  }
  assert.deepEqual(questionBankAnswerKeys("C", {}, "single"), []);
});
