export type NormalizedQuizQuestionType =
  | "choice"
  | "multiple_select"
  | "concept"
  | "fill_in_blank"
  | "short_answer"
  | "written"
  | "coding";

export const QUIZ_QUESTION_TYPES: ReadonlyArray<NormalizedQuizQuestionType> = [
  "choice",
  "multiple_select",
  "concept",
  "fill_in_blank",
  "short_answer",
  "written",
  "coding",
];

const QUESTION_TYPE_ALIASES: Record<string, NormalizedQuizQuestionType> = {
  choice: "choice",
  multiple_choice: "choice",
  "multiple-choice": "choice",
  mcq: "choice",
  multiple_select: "multiple_select",
  "multiple-select": "multiple_select",
  multi_select: "multiple_select",
  select_all_that_apply: "multiple_select",
  concept: "concept",
  true_false: "concept",
  "true-false": "concept",
  tf: "concept",
  judgement: "concept",
  fill_in_blank: "fill_in_blank",
  "fill-in-the-blank": "fill_in_blank",
  fill_in_the_blank: "fill_in_blank",
  cloze: "fill_in_blank",
  short_answer: "short_answer",
  "short-answer": "short_answer",
  written: "written",
  open_ended: "written",
  "open-ended": "written",
  open_response: "written",
  "open-response": "written",
  essay: "written",
  coding: "coding",
  code: "coding",
  programming: "coding",
};

export function normalizeQuizQuestionType(
  value: unknown,
): NormalizedQuizQuestionType {
  const normalized = String(value || "")
    .trim()
    .toLowerCase()
    .replace(/\s+/g, "_");
  return QUESTION_TYPE_ALIASES[normalized] || "short_answer";
}

export function isChoiceQuizQuestion(value: unknown): boolean {
  return normalizeQuizQuestionType(value) === "choice";
}

export function isMultipleSelectQuizQuestion(value: unknown): boolean {
  return normalizeQuizQuestionType(value) === "multiple_select";
}

/** Option keys from "A,C" / "AC" / ["A","C"], deduped in A-D order. */
export function parseOptionKeys(value: unknown): string[] {
  const tokens = Array.isArray(value)
    ? value.map((v) => String(v ?? "").trim().toUpperCase())
    : String(value ?? "")
        .toUpperCase()
        .split(/[,;\s]+/)
        .filter(Boolean);
  const flat =
    tokens.length === 1 && tokens[0].length > 1 && /^[A-D]+$/.test(tokens[0])
      ? tokens[0].split("")
      : tokens;
  return ["A", "B", "C", "D"].filter((key) => flat.includes(key));
}

export function isConceptQuizQuestion(value: unknown): boolean {
  return normalizeQuizQuestionType(value) === "concept";
}

export function isFillInBlankQuizQuestion(value: unknown): boolean {
  return normalizeQuizQuestionType(value) === "fill_in_blank";
}

export function isFreeTextQuizQuestion(value: unknown): boolean {
  const t = normalizeQuizQuestionType(value);
  return t === "short_answer" || t === "written" || t === "coding";
}

export function resolveChoiceAnswerKey(
  correctAnswer: unknown,
  options: Record<string, string> | null | undefined,
): string {
  const correct = String(correctAnswer || "").trim();
  if (!correct || !options) return "";

  const directKey = correct.toUpperCase();
  const keys = Object.keys(options);
  const findKey = (label: string) => {
    const matching = keys.filter((key) => key.toUpperCase() === label);
    return matching.length === 1 ? matching[0] : undefined;
  };
  const direct = findKey(directKey);
  if (direct) return direct.toUpperCase();

  const normalizedAnswer = correct.toLowerCase();
  const textMatches = keys.filter(
    (key) => String(options[key] || "").trim().toLowerCase() === normalizedAnswer,
  );
  // An explicit label and an exact option text must not name different options.
  const match = correct.match(/^(?:\(([a-z])\)|([a-z])\s*[).:\-])(?:\s*(.*))?$/i);
  if (match) {
    const key = findKey((match[1] || match[2]).toUpperCase());
    const text = (match[3] || "").trim().toLowerCase();
    if (!key || textMatches.some((other) => other !== key)) return "";
    if (textMatches.length === 1 || !text || text === options[key].trim().toLowerCase()) {
      return key.toUpperCase();
    }
    return "";
  }
  return textMatches.length === 1 ? textMatches[0].toUpperCase() : "";
}

/**
 * Canonical T/F answer for ``concept`` questions. The backend pipeline
 * normalizes the model's output into the lowercase strings ``"true"`` /
 * ``"false"``; callers should compare against this exactly.
 */
export function resolveConceptAnswer(
  correctAnswer: unknown,
): "true" | "false" | "" {
  const normalized = String(correctAnswer || "")
    .trim()
    .toLowerCase();
  if (normalized === "true") return "true";
  if (normalized === "false") return "false";
  return "";
}
