import { describe, expect, it } from "vitest";
import {
  hasPaperAttachment,
  parseCountText,
  quizConfigIssues,
} from "@/lib/quiz-config-validation";
import {
  buildQuizWSConfig,
  DEFAULT_QUIZ_CONFIG,
  quizTypeCounts,
  type DeepQuestionFormConfig,
} from "@/lib/quiz-types";

const config = (patch: Partial<DeepQuestionFormConfig> = {}) => ({
  ...DEFAULT_QUIZ_CONFIG,
  ...patch,
});
const twoTypes = (patch: Partial<DeepQuestionFormConfig> = {}) =>
  config({ question_types: ["choice", "short_answer"], ...patch });

describe("parseCountText", () => {
  it.each([
    ["10", 10],
    [" 7 ", 7],
    ["１０", 10],
    ["010", 10],
    ["", 0],
    ["0", 0],
    ["-3", 0],
    ["1.5", 0],
    ["1e3", 0],
    ["abc", 0],
  ])("reads %j as %i", (text, expected) => {
    expect(parseCountText(text)).toBe(expected);
  });
});

describe("custom count", () => {
  it.each([
    [0, false],
    [1, true],
    [50, true],
    [51, false],
    [99, false],
  ])("%i questions valid: %s", (num_questions, valid) => {
    expect(quizConfigIssues(config({ num_questions }), false)).toHaveLength(
      valid ? 0 : 1,
    );
  });

  it("asks for one question per selected type", () => {
    expect(quizConfigIssues(twoTypes({ num_questions: 1 }), false)).toEqual([
      { field: "count", reason: "types", min: 2 },
    ]);
    expect(quizConfigIssues(twoTypes({ num_questions: 2 }), false)).toEqual([]);
  });
});

describe("type split", () => {
  it("splits evenly with the remainder on the first types", () => {
    expect(quizTypeCounts(twoTypes({ num_questions: 10 }))).toEqual({
      choice: 5,
      short_answer: 5,
    });
    expect(quizTypeCounts(twoTypes({ num_questions: 11 }))).toEqual({
      choice: 6,
      short_answer: 5,
    });
  });

  it("uses the learner's split only while it adds up to the count", () => {
    const saved = twoTypes({
      num_questions: 10,
      per_type_counts: { choice: 3, short_answer: 7 },
    });
    expect(quizTypeCounts(saved)).toEqual({ choice: 3, short_answer: 7 });
    expect(quizTypeCounts({ ...saved, num_questions: 12 })).toEqual({
      choice: 6,
      short_answer: 6,
    });
  });

  it("ignores counts of types that are no longer selected", () => {
    expect(
      quizTypeCounts(
        config({
          num_questions: 10,
          question_types: ["choice", "coding"],
          per_type_counts: { choice: 3, short_answer: 7 },
        }),
      ),
    ).toEqual({ choice: 5, coding: 5 });
  });

  it.each([0, 1, 99])("has nothing to split for a count of %i", (count) => {
    expect(quizTypeCounts(twoTypes({ num_questions: count }))).toEqual({});
  });

  it("sends the split the panel shows", () => {
    const cfg = twoTypes({ num_questions: 10 });
    expect(buildQuizWSConfig(cfg)).toMatchObject({
      num_questions: 10,
      question_types: ["choice", "short_answer"],
      per_type_counts: quizTypeCounts(cfg),
    });
  });
});

describe("mimic source", () => {
  const mimic = config({ mode: "mimic" });

  it("has no default source", () => {
    expect(quizConfigIssues(mimic, false)).toEqual([
      { field: "paper", reason: "missing" },
    ]);
    expect(quizConfigIssues({ ...mimic, paper_path: "  " }, false)).toHaveLength(1);
  });

  it("accepts a parsed folder or a document", () => {
    expect(quizConfigIssues({ ...mimic, paper_path: "exam-1" }, false)).toEqual([]);
    expect(quizConfigIssues(mimic, true)).toEqual([]);
  });

  it.each([
    [0, 1],
    [1, 0],
    [100, 0],
    [101, 1],
  ])("max %i gives %i issues", (max_questions, count) => {
    expect(quizConfigIssues({ ...mimic, max_questions }, true)).toHaveLength(count);
  });

  it("does not let the hidden mode's fields block this one", () => {
    expect(quizConfigIssues({ ...mimic, num_questions: 0 }, true)).toEqual([]);
    expect(quizConfigIssues(config({ max_questions: 0 }), false)).toEqual([]);
  });

  it("counts readable documents, not images, quotes or answers", () => {
    expect(hasPaperAttachment([{ type: "pdf", filename: "exam.pdf" }])).toBe(true);
    expect(hasPaperAttachment([{ type: "file", filename: "Exam.DOCX" }])).toBe(true);
    expect(hasPaperAttachment([])).toBe(false);
    expect(
      hasPaperAttachment([
        { type: "image", filename: "page.png" },
        { type: "quote", filename: "quote.md" },
        { type: "answer", filename: "answer-1.json" },
      ]),
    ).toBe(false);
  });

  // Mirrors capability.py (PDF by name, type or MIME) and
  // document_extractor.is_document_extension (everything else by extension).
  it.each([
    ["a PDF without an extension", "file", "exam", "application/pdf", true],
    ["an upper-case extension", "file", "EXAM.PDF", undefined, true],
    ["text without an extension", "file", "LICENSE", "text/plain", false],
    ["an unknown extension", "file", "exam.foo", "text/plain", false],
    ["a bare dotfile", "file", ".env", "text/plain", false],
    ["a named dot extension", "file", "exam.env", "", true],
    ["an SVG", "file", "figure.svg", "image/svg+xml", true],
  ])("%s", (_name, type, filename, mimeType, expected) => {
    expect(hasPaperAttachment([{ type, filename, mimeType }])).toBe(expected);
  });
});
